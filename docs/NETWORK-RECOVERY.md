# Production network recovery (opt-in)

On December 17, 2026, Docker restored the Pi's containers after boot but
Pi-hole had no network endpoints and Caddy lacked its infra endpoint.
Both containers appeared running; the configured private DNS/HTTPS port
bindings were present but inactive. Restarting the containers did not
restore the connections. Connecting each to the original infra bridge
restored private DNS and host port publication. The underlying cause of
Docker losing the endpoints is not yet proven.

## Install on the Pi

Use the current **seven-overlay canonical Production deployment** documented
in [operations](OPERATIONS.md). Do not install this on staging, legacy
overlays, partial profiles, or before completing an intentional network
migration. Installing is an explicit operator action, not part of an
automatic deployment.

From a reviewed checkout:

```bash
sudo bash scripts/install-network-recovery.sh --plan
sudo bash scripts/install-network-recovery.sh --apply
sudo bash scripts/install-network-recovery.sh --status
```

The plan performs a read-only live check. Apply requires that the canonical
network inventory and DNS/HTTPS probes are healthy first. It installs a
root-owned independent Python worker under /usr/local/libexec, enables a
systemd timer (45 seconds after boot, then every two minutes), and performs
an immediate check. Dependencies: Docker CLI/daemon, Python 3, iproute2,
dig (dnsutils), curl, and systemd. No image build or pull is performed.
The timer will not start a stopped Docker service.

For a read-only ad hoc check (exit 0 = network and probe checks passed):

```bash
sudo python3 -B scripts/network_recovery.py --check
```

Run the installed recovery immediately, or view the journal:

```bash
sudo systemctl start homeaway-network-recovery.service
sudo journalctl -u homeaway-network-recovery.service -n 80 --no-pager
systemctl list-timers homeaway-network-recovery.timer
```

The worker logs fixed service names, discrepancies, repair attempts and
probe results, never raw Docker inspect data, response bodies or secrets.
It checks DNS over UDP and TCP and tests the canonical HTTPS hostnames
using the configured LAN IP and validated TLS. DNS and HTTPS are tested
separately, so one failure does not mask the other. Host-local checks do
not prove remote-client DNS, live WireGuard connectivity or login behavior.

## Automatic action and safety boundaries

- Audits the exact expected network membership of all 14 canonical
  services. CI compares the fixed inventory to the resolved Production
  Compose configuration, including the infra bridge and gateway priority.
- Automatically repairs **only** a completely missing infra endpoint on
  the existing running Pi-hole or Caddy container, using their Compose
  aliases and gateway priorities (0 and 100 respectively).
- Requires the exact Compose container identities, expected other
  endpoints, the canonical local dual-stack bridge and its Compose labels,
  and exactly the expected private DNS/HTTPS host port bindings on an
  IPv4 address presently assigned to the host.
- Reports missing/stopped services, other missing or unexpected
  networks, partially registered endpoints, active-vs-configured port
  differences, and failing DNS/HTTPS probes. It deliberately does not
  attempt to fix these other failure modes. A probe failure alone is
  never a reason to mutate Docker networking.
- Never disconnects an existing endpoint, restarts a container or Docker,
  creates/deletes networks, changes host port bindings, modifies router
  DNS, starts an intentionally stopped container, or broadens a private
  network to repair an application. A different existing gateway priority
  is reported as a warning; correcting it requires operator review.
- If another Docker error prevents a repair, the operation is logged and
  the next timer run rechecks current state. No destructive fallback.
- Avoid running during an intentional networking migration. Disable the
  timer before such maintenance, then re-enable after validating the
  canonical stack. Updating the Git checkout alone does not replace the
  root-owned installed worker; re-run the explicit installer.

## Disable, rollback, and validate

Temporarily pause automatic repair:

```bash
sudo systemctl disable --now homeaway-network-recovery.timer
sudo systemctl stop homeaway-network-recovery.service
```

Remove the installed worker and systemd units:

```bash
sudo bash scripts/install-network-recovery.sh --rollback
```

Rollback does not undo a restored attachment, remove data, or change the
running network. Reverting a network repair would intentionally disrupt
service and is not part of rollback.

Before considering a planned reboot test, confirm the household has a
DNS outage/rollback plan. After reboot, check the timer journal, direct
DNS queries and HTTPS routes from a LAN client. Do not deliberately
disconnect live DNS or the gateway just to test the timer.
Unit tests simulate the observed incident and refusal cases; actual
Pi hardware and reboot recovery require operator validation.
