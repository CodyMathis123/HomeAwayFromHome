#!/usr/bin/env python3
"""Check canonical Production networking; only repair the observed infra detach."""
from __future__ import annotations

import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys

PROJECT = "homeawayfromhome"
INFRA = PROJECT + "_infra"
# Canonical seven-overlay Production deployment. The CI resolved-config
# contract checks this inventory; never infer permissions from running peers.
EXPECTED = {
    "pihole": {"infra"},
    "gateway": {"infra", "pc-control", "account-directory"},
    "portal": {"infra"},
    "wg-easy": {"infra"},
    "grafana": {"infra"},
    "victoria-metrics": {"infra"},
    "telemetry-ingest": {"infra"},
    "pihole-exporter": {"infra"},
    "pi-node-exporter": {"infra"},
    "metrics-diagnostics": {"infra", "pc-control"},
    "pc-control": {"pc-control"},
    "authelia": {"pc-control", "account-directory", "authelia-mail-egress"},
    "lldap": {"account-directory", "account-ui"},
    "account-broker": {"account-directory", "pc-control"},
}
REPAIR_PRIORITY = {"pihole": 0, "gateway": 100}
HOSTS = ("home.homeawayfromhome.house", "metrics.homeawayfromhome.house",
         "auth.homeawayfromhome.house")
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root", "LC_ALL": "C"}
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]


def run(*args: str, timeout: int = 10) -> subprocess.CompletedProcess[str]:
    # Never echo commands' raw output/errors: Docker inspect contains secrets.
    return subprocess.run(args, text=True, capture_output=True, timeout=timeout,
                          env=ENV, check=False)


def docker_json(*args: str):
    result = run(*DOCKER, *args)
    if result.returncode:
        raise RuntimeError("Docker " + args[0] + " failed")
    return json.loads(result.stdout)


def containers() -> dict:
    result = run(*DOCKER, "ps", "-aq", "--filter",
                 f"label=com.docker.compose.project={PROJECT}")
    if result.returncode:
        raise RuntimeError("Docker ps failed")
    ids = result.stdout.split()
    if not ids:
        raise RuntimeError("No canonical Compose project containers found")
    rows = docker_json("inspect", "--type", "container", *ids)
    return {row["Name"].lstrip("/"): row for row in rows}


def named(rows: dict, service: str) -> dict | None:
    row = rows.get(f"{PROJECT}-{service}-1")
    if not row:
        return None
    labels = row.get("Config", {}).get("Labels") or {}
    if (labels.get("com.docker.compose.project") != PROJECT or
            labels.get("com.docker.compose.service") != service or
            labels.get("com.docker.compose.container-number") != "1" or
            labels.get("com.docker.compose.oneoff", "").lower() != "false"):
        return None
    return row


def configured_ports(row: dict) -> set[tuple[str, str, str]]:
    bindings = row["HostConfig"]["PortBindings"] or {}
    return {(port, binding["HostIp"], binding["HostPort"])
            for port, values in bindings.items() for binding in (values or [])}


def lan_address(rows: dict, local_ips: set[str]) -> str:
    """Permit only canonical DNS and HTTPS bindings on the same local RFC1918 IP."""
    pi = named(rows, "pihole")
    gateway = named(rows, "gateway")
    if not pi or not gateway:
        raise ValueError("canonical DNS/gateway container identity not verified")
    dns, web = configured_ports(pi), configured_ports(gateway)
    addresses = {binding[1] for binding in dns | web}
    if len(addresses) != 1:
        raise ValueError("DNS and HTTPS configured addresses differ")
    address = addresses.pop()
    ip = ipaddress.IPv4Address(address)
    if not any(ip in ipaddress.IPv4Network(cidr) for cidr in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("configured address is not RFC1918")
    if (dns != {("53/tcp", address, "53"), ("53/udp", address, "53")} or
            web != {("8443/tcp", address, "443")}):
        raise ValueError("unexpected configured DNS/HTTPS port bindings")
    if address not in local_ips:
        raise ValueError("configured LAN address not yet present on host")
    return address


def local_addresses() -> set[str]:
    result = run("ip", "-j", "-4", "address", "show")
    if result.returncode:
        raise RuntimeError("could not read local IP addresses")
    return {addr["local"] for iface in json.loads(result.stdout)
            for addr in iface.get("addr_info", []) if addr.get("family") == "inet"}


def verify_infra(network: dict) -> None:
    labels = network.get("Labels") or {}
    subnets = {item.get("Subnet") for item in network.get("IPAM", {}).get("Config", [])}
    if (network.get("Name") != INFRA or network.get("Driver") != "bridge" or
            network.get("Scope") != "local" or network.get("Internal") is not False or
            network.get("EnableIPv6") is not True or
            labels.get("com.docker.compose.project") != PROJECT or
            labels.get("com.docker.compose.network") != "infra" or
            subnets != {"10.42.42.0/24", "fdcc:ad94:bacf:61a3::/64"}):
        raise ValueError("infra bridge does not match canonical Compose definition")


def memberships(row: dict) -> dict:
    return row["NetworkSettings"]["Networks"] or {}


def active_ports(row: dict) -> set[tuple[str, str, str]]:
    bindings = row["NetworkSettings"]["Ports"] or {}
    return {(port, binding["HostIp"], binding["HostPort"])
            for port, values in bindings.items() for binding in (values or [])}


def audit(rows: dict) -> bool:
    ok = True
    for service, keys in EXPECTED.items():
        row = named(rows, service)
        if row is None:
            print(f"FAIL {service}: missing container or unexpected Compose identity")
            ok = False
            continue
        if not row.get("State", {}).get("Running") or row["State"].get("Paused"):
            print(f"FAIL {service}: not running (left untouched)")
            ok = False
            continue
        expected = {f"{PROJECT}_{key}" for key in keys}
        endpoints = memberships(row)
        missing = expected - endpoints.keys()
        extra = endpoints.keys() - expected
        incomplete = {name for name, endpoint in endpoints.items()
                      if not endpoint or not endpoint.get("EndpointID") or
                      not endpoint.get("IPAddress")}
        if missing or extra or incomplete:
            print(f"FAIL {service}: missing={sorted(missing)} "
                  f"unexpected={sorted(extra)} incomplete={sorted(incomplete)}")
            ok = False
        if service in REPAIR_PRIORITY:
            if active_ports(row) != configured_ports(row):
                print(f"FAIL {service}: configured and active host bindings differ")
                ok = False
            endpoint = endpoints.get(INFRA) or {}
            if endpoint and endpoint.get("GwPriority", 0) != REPAIR_PRIORITY[service]:
                print(f"WARN {service}: infra gateway priority differs; "
                      "existing endpoint left untouched")
    return ok


def repair(rows: dict, network: dict, apply: bool) -> None:
    """Only attach an entirely absent infra endpoint; never detach or restart."""
    verify_infra(network)
    network_id = network["Id"]
    for service, priority in REPAIR_PRIORITY.items():
        row = named(rows, service)
        if row is None:
            continue
        endpoints = memberships(row)
        expected = {f"{PROJECT}_{key}" for key in EXPECTED[service]}
        if not row.get("State", {}).get("Running") or row["State"].get("Paused"):
            continue
        # Do not touch partially inconsistent endpoints, unexpected network
        # membership, or containers with other missing required bridges.
        if INFRA in endpoints or row["Id"] in (network.get("Containers") or {}):
            continue
        if set(endpoints) != expected - {INFRA} or any(
                not endpoint or not endpoint.get("EndpointID") or
                not endpoint.get("IPAddress") for endpoint in endpoints.values()):
            print(f"SKIP {service}: other network discrepancies require operator review")
            continue
        if not apply:
            print(f"PLAN {service}: reattach infra (gateway priority {priority})")
            continue
        # Use IDs rather than names so a concurrent replacement cannot be targeted.
        result = run(*DOCKER, "network", "connect", "--alias", service,
                     "--alias", f"{PROJECT}-{service}-1", "--gw-priority",
                     str(priority), network_id, row["Id"], timeout=20)
        if result.returncode:
            print(f"FAIL {service}: network connect failed; inspect Docker journal")
        else:
            print(f"REPAIRED {service}: reattached infra (gateway priority {priority})")


def probe_dns(address: str, host: str, tcp: bool = False) -> bool:
    args = ["dig", "-r", f"@{address}", host, "A", "+short", "+time=2", "+tries=1"]
    if tcp:
        args.append("+tcp")
    result = run(*args, timeout=5)
    if result.returncode:
        return False
    answers = set()
    for line in result.stdout.splitlines():
        try:
            answers.add(str(ipaddress.IPv4Address(line.strip())))
        except ValueError:
            continue
    return (answers == {address} if host in HOSTS else
            any(ipaddress.IPv4Address(answer).is_global for answer in answers))


def probe_https(address: str, host: str) -> bool:
    result = run("curl", "--disable", "--noproxy", "*", "--proto", "=https",
                 "--connect-timeout", "3", "--max-time", "5",
                 "--resolve", f"{host}:443:{address}", "--silent", "--show-error",
                 "--output", "/dev/null", "--write-out", "%{http_code}",
                 f"https://{host}/", timeout=8)
    return result.returncode == 0 and result.stdout.isdigit() and 200 <= int(result.stdout) < 400


def probes(address: str) -> bool:
    ok = True
    checks = [(f"UDP DNS {host}", lambda host=host: probe_dns(address, host))
              for host in (*HOSTS, "example.com")]
    checks.append(("TCP DNS portal", lambda: probe_dns(address, HOSTS[0], tcp=True)))
    checks += [(f"HTTPS {host}", lambda host=host: probe_https(address, host))
               for host in HOSTS]
    for label, check in checks:
        try:
            passed = check()
        except (OSError, subprocess.TimeoutExpired):
            passed = False
        print(f"{'PASS' if passed else 'FAIL'} {label}")
        ok &= passed
    return ok


def check(apply: bool) -> int:
    rows = containers()
    address = lan_address(rows, local_addresses())
    network = docker_json("network", "inspect", INFRA)[0]
    repair(rows, network, apply)
    # Re-read runtime state even after a failed or partial repair.
    healthy = audit(containers() if apply else rows)
    reachable = probes(address)
    print("PASS canonical network and endpoint checks" if healthy and reachable
          else "FAIL one or more checks; no additional automatic actions")
    return 0 if healthy and reachable else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="read-only (default)")
    modes.add_argument("--repair", action="store_true", help="opt-in bounded repair")
    args = parser.parse_args()
    try:
        if not args.repair:
            return check(False)
        if os.geteuid() != 0:
            raise ValueError("--repair requires root")
        # systemd also serializes its unit. Serialize manual repair runs too.
        directory = Path("/run/homeaway-network-recovery")
        directory.mkdir(mode=0o700, exist_ok=True)
        with (directory / "repair.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("SKIP another network recovery run is active")
                return 0
            return check(True)
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, KeyError, TypeError) as exc:
        # Never interpolate unexpected exceptions/JSON/command output into journal.
        print(f"FAIL preflight or inspection ({type(exc).__name__}); "
              "no further automatic actions", file=sys.stderr)
        if type(exc) in (ValueError, RuntimeError) and not isinstance(exc, json.JSONDecodeError):
            # These are the fixed, non-secret validation messages above; IPv4Address
            # errors use a subclass and are deliberately not emitted.
            print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
