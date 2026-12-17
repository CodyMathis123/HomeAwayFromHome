"""Synthetic Docker snapshots; no Docker, DNS, network or root access."""
from contextlib import redirect_stdout
import copy
import importlib.util
import io
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("network_recovery", ROOT / "scripts/network_recovery.py")
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)
IP = "192.168.1.43"


def endpoint(priority=0):
    return {"EndpointID": "endpoint", "IPAddress": "10.42.42.2", "GwPriority": priority}


def row(service, missing=()):
    bindings = {}
    if service == "pihole":
        bindings = {key: [{"HostIp": IP, "HostPort": "53"}] for key in ("53/tcp", "53/udp")}
    if service == "gateway":
        bindings = {"8443/tcp": [{"HostIp": IP, "HostPort": "443"}]}
    return {
        "Id": f"id-{service}",
        "Name": f"/homeawayfromhome-{service}-1",
        "Config": {"Labels": {"com.docker.compose.project": recovery.PROJECT,
                              "com.docker.compose.service": service,
                              "com.docker.compose.container-number": "1",
                              "com.docker.compose.oneoff": "False"},
                   "Env": ["SECRET=DO-NOT-PRINT"]},
        "State": {"Running": True, "Paused": False},
        "HostConfig": {"PortBindings": bindings},
        "NetworkSettings": {
            "Networks": {f"{recovery.PROJECT}_{net}": endpoint(
                recovery.REPAIR_PRIORITY.get(service, 0) if net == "infra" else 0)
                for net in recovery.EXPECTED[service] - set(missing)},
            "Ports": {} if "infra" in missing else copy.deepcopy(bindings),
        },
    }


def snapshot(failure=False):
    return {f"{recovery.PROJECT}-{svc}-1": row(svc, ["infra"] if
            failure and svc in recovery.REPAIR_PRIORITY else []) for svc in recovery.EXPECTED}


def infra(rows):
    return {"Id": "infra-id", "Name": recovery.INFRA, "Driver": "bridge",
            "Scope": "local", "Internal": False, "EnableIPv6": True,
            "Labels": {"com.docker.compose.project": recovery.PROJECT,
                       "com.docker.compose.network": "infra"},
            "IPAM": {"Config": [{"Subnet": "10.42.42.0/24"},
                                {"Subnet": "fdcc:ad94:bacf:61a3::/64"}]},
            "Containers": {r["Id"]: {} for r in rows.values()
                           if recovery.INFRA in recovery.memberships(r)}}


class NetworkRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.redirect = redirect_stdout(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def test_healthy_stack_no_mutations(self):
        rows = snapshot()
        with patch.object(recovery, "run") as cmd:
            recovery.repair(rows, infra(rows), True)
            self.assertTrue(recovery.audit(rows))
            cmd.assert_not_called()

    def test_exact_incident_preview_then_repair(self):
        rows = snapshot(True)
        with patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as cmd:
            recovery.repair(rows, infra(rows), False)
            cmd.assert_not_called()
            self.assertFalse(recovery.audit(rows))
            recovery.repair(rows, infra(rows), True)
            self.assertEqual(cmd.call_count, 2)
            for service, priority, call in zip(("pihole", "gateway"), ("0", "100"), cmd.call_args_list):
                self.assertEqual(call.args, tuple(recovery.DOCKER) + (
                    "network", "connect", "--alias", service, "--alias",
                    f"homeawayfromhome-{service}-1", "--gw-priority",
                    priority, "infra-id", f"id-{service}"))
            self.assertNotIn("DO-NOT-PRINT", self.output.getvalue())

    def test_recheck_after_repair_and_probe_failure_status(self):
        before, after = snapshot(True), snapshot()
        with patch.object(recovery, "containers", side_effect=[before, after]), \
             patch.object(recovery, "local_addresses", return_value={IP}), \
             patch.object(recovery, "docker_json", return_value=[infra(before)]), \
             patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, "", "")), \
             patch.object(recovery, "probes", return_value=True) as probes:
            self.assertEqual(recovery.check(True), 0)
            probes.assert_called_once_with(IP)
        with patch.object(recovery, "containers", return_value=after), \
             patch.object(recovery, "local_addresses", return_value={IP}), \
             patch.object(recovery, "docker_json", return_value=[infra(after)]), \
             patch.object(recovery, "probes", return_value=False), \
             patch.object(recovery, "run") as cmd:
            self.assertEqual(recovery.check(True), 1)
            cmd.assert_not_called()

    def test_refuse_bad_binding_wrong_ip_and_lan_not_ready(self):
        rows = snapshot(True)
        self.assertEqual(recovery.lan_address(rows, {IP}), IP)
        with self.assertRaises(ValueError):
            recovery.lan_address(rows, set())
        pihole = rows["homeawayfromhome-pihole-1"]
        pihole["HostConfig"]["PortBindings"]["53/tcp"][0]["HostIp"] = "0.0.0.0"
        with self.assertRaises(ValueError):
            recovery.lan_address(rows, {IP})

    def test_wrong_bridge_rejected(self):
        rows = snapshot(True)
        net = infra(rows)
        net["Internal"] = True
        with patch.object(recovery, "run") as cmd:
            with self.assertRaises(ValueError):
                recovery.repair(rows, net, True)
            cmd.assert_not_called()

    def test_partial_or_stale_endpoint_never_disconnected(self):
        rows = snapshot(True)
        pi = rows["homeawayfromhome-pihole-1"]
        pi["NetworkSettings"]["Networks"][recovery.INFRA] = {"EndpointID": ""}
        gateway = rows["homeawayfromhome-gateway-1"]
        net = infra(rows)
        net["Containers"][gateway["Id"]] = {}
        with patch.object(recovery, "run") as cmd:
            recovery.repair(rows, net, True)
            cmd.assert_not_called()
            self.assertFalse(recovery.audit(rows))

    def test_stop_pause_and_unexpected_membership_not_mutated(self):
        rows = snapshot(True)
        rows["homeawayfromhome-pihole-1"]["State"]["Running"] = False
        gateway = rows["homeawayfromhome-gateway-1"]
        gateway["NetworkSettings"]["Networks"]["other"] = endpoint()
        with patch.object(recovery, "run") as cmd:
            recovery.repair(rows, infra(rows), True)
            cmd.assert_not_called()
        rows["homeawayfromhome-pihole-1"]["State"]["Running"] = True
        rows["homeawayfromhome-pihole-1"]["State"]["Paused"] = True
        with patch.object(recovery, "run") as cmd:
            recovery.repair(rows, infra(rows), True)
            cmd.assert_not_called()

    def test_wrong_identity_and_other_missing_network_refused(self):
        rows = snapshot(True)
        rows["homeawayfromhome-pihole-1"]["Config"]["Labels"]["com.docker.compose.service"] = "impostor"
        del rows["homeawayfromhome-gateway-1"]["NetworkSettings"]["Networks"]["homeawayfromhome_pc-control"]
        with patch.object(recovery, "run") as cmd:
            recovery.repair(rows, infra(rows), True)
            cmd.assert_not_called()

    def test_other_service_loss_and_active_ports_not_repaired(self):
        rows = snapshot()
        rows["homeawayfromhome-authelia-1"]["NetworkSettings"]["Networks"] = {}
        rows["homeawayfromhome-gateway-1"]["NetworkSettings"]["Ports"] = {}
        with patch.object(recovery, "run") as cmd:
            recovery.repair(rows, infra(rows), True)
            cmd.assert_not_called()
            self.assertFalse(recovery.audit(rows))

    def test_gateway_priority_drift_warns_without_detach(self):
        rows = snapshot()
        recovery.memberships(rows["homeawayfromhome-gateway-1"])[recovery.INFRA]["GwPriority"] = 0
        with patch.object(recovery, "run") as cmd:
            recovery.repair(rows, infra(rows), True)
            self.assertTrue(recovery.audit(rows))
            cmd.assert_not_called()
        self.assertIn("gateway priority differs", self.output.getvalue())

    def test_dns_answers_and_https_tls_contract(self):
        with patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, IP+"\n", "")) as cmd:
            self.assertTrue(recovery.probe_dns(IP, recovery.HOSTS[0], tcp=True))
            self.assertIn("+tcp", cmd.call_args.args)
        with patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, "203.0.113.10\n", "")):
            self.assertFalse(recovery.probe_dns(IP, recovery.HOSTS[0]))
        with patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, "0.0.0.0\n", "")):
            self.assertFalse(recovery.probe_dns(IP, "example.com"))
        with patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, "93.184.216.34\n", "")):
            self.assertTrue(recovery.probe_dns(IP, "example.com"))
        with patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, "302", "")) as cmd:
            self.assertTrue(recovery.probe_https(IP, recovery.HOSTS[0]))
            self.assertIn(f"{recovery.HOSTS[0]}:443:{IP}", cmd.call_args.args)
            self.assertNotIn("--insecure", cmd.call_args.args)
            self.assertNotIn("-L", cmd.call_args.args)
        with patch.object(recovery, "run", return_value=subprocess.CompletedProcess([], 0, "502", "")):
            self.assertFalse(recovery.probe_https(IP, recovery.HOSTS[0]))

    def test_no_secrets_or_restart_or_mutable_checkout_in_units(self):
        unit = (ROOT / "systemd/homeaway-network-recovery.service").read_text()
        self.assertIn("After=docker.service network-online.target", unit)
        self.assertIn("ProtectHome=true", unit)
        self.assertIn("ExecStart=/usr/bin/python3 -B /usr/local/libexec/", unit)
        self.assertIn("--repair", unit)
        timer = (ROOT / "systemd/homeaway-network-recovery.timer").read_text()
        self.assertIn("OnBootSec=45s", timer)
        self.assertIn("OnCalendar=*-*-* *:0/2:00", timer)


if __name__ == "__main__":
    unittest.main()
