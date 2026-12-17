# Operations and disaster recovery

## Everyday commands

```bash
docker compose ps
docker compose logs --tail=100 pihole wg-easy portal
bash scripts/inspect-vpn.sh
bash scripts/smoke.sh
bash scripts/doctor.sh
```

Portal: `http://PI_LAN_IP:8088`. Pi-hole: `http://PI_LAN_IP:8080/admin/`. WireGuard UI through SSH: `ssh -L 51821:127.0.0.1:51821 user@PI_LAN_IP`, then open `http://127.0.0.1:51821`.

## Automatic recovery of missing Docker network attachments

See [Production network recovery](NETWORK-RECOVERY.md) for the optional host-side timer that audits canonical Production network membership and reattaches only a completely missing Pi-hole/Caddy infra endpoint. Install explicitly after a successful read-only preflight; do not enable it during intentional network migrations.

## Optional Grafana and VictoriaMetrics

See [telemetry guide](TELEMETRY.md). Provisioning config and dashboards are version controlled. TLS certificates and tokens are generated locally and are not stored in Git. The metrics profile is opt-in:

```bash
sudo bash scripts/init-telemetry.sh  # only the first time; credentials never overwritten
docker compose --profile metrics up -d --build grafana telemetry-ingest
```

Grafana is LAN/VPN-only at `http://PI_LAN_IP:3000`. VictoriaMetrics never publishes its HTTP API, and SensorDash writes through the authenticated HTTPS receiver on `https://PI_LAN_IP:8429/ingest`. The private server certificate expires after 365 days and must be rotated, alongside updated Windows collector trust if the CA changes.

## Production permission and recovery audit

Run the read-only production audit before releases and after restoring from
backup. It prints file modes and path presence but never prints secret values
or repairs permissions:

```bash
sudo python3 scripts/audit-production.py
```

It detects either the canonical `control/gateway/Caddyfile.production` **or**
the active account-recovery `control/gateway/Caddyfile.account-recovery` mount,
checks that **the mounted config** is readable by non-root Caddy, verifies the
Cloudflare token is **root-owned mode 0400 or 0600**, and rejects an unexpected
gateway Caddyfile. It also checks the account-broker Dockerfile. These checks prevent the two startup failures observed during the
HTTPS cutover: Caddy reading a mode-0600 Caddyfile, and an unprivileged Python
container reading a mode-0600 `app.py`. The API Dockerfile also uses
`COPY --chmod=0644` so the built image is independent of checkout modes.

The audit lists host inventory and SSH-trust paths that remain outside
`scripts/backup.sh`. A presence check is **not** a usable backup or restore
verification. Never `chmod 644` a private key or token to repair a startup
failure; investigate intended owner/group and container file permissions.

## Current account email, file modes, and Compose overlays

The live production stack has optional account-recovery and Authelia SMTP
overlays already enabled. Both LLDAP invitation mail and a real Authelia
factor-removal notification were received via Resend (Nov 1, 2026). The
filesystem notifier is now inactive, but `notification.txt` and the
original notifier YAML remain on disk as historical and rollback material.

Use **these exact overlays in this order** when validating the complete
active project or recreating identity containers:

```bash
files=(
  -f compose.yaml
  -f compose.control.yaml
  -f compose.accounts.yaml
  -f compose.computers.yaml
  -f compose.production.yaml
  -f compose.account-recovery.yaml
  -f compose.authelia-smtp.yaml
)
profiles=(--profile control --profile accounts --profile metrics)
sudo docker compose "${files[@]}" "${profiles[@]}" config -q
```

Use targeted `up -d --no-deps` with those overlays for approved
service changes. Do not replace this with the historical DNS-01 staging
overlays or an unqualified `docker compose up`. Changes to gateway
config require **Caddy-only** validation and recreation, with no DNS/VPN
service changes.

The private Caddy source file mounted at
`/etc/caddy/Caddyfile` must be readable by the unprivileged gateway.
Prepare the correct current variant, without touching credentials:

```bash
python3 scripts/prepare-gateway-permissions.py --plan --config account-recovery
python3 scripts/prepare-gateway-permissions.py --apply --config account-recovery
sudo python3 scripts/audit-production.py
```

All Python application Dockerfiles now use `COPY --chmod=0644` for
files executed/read by UID 65534; checkout file modes should not propagate
to an unreadable container image. This covers `pc-control`,
`account-broker`, `portal`, `telemetry-ingest`, `pihole-exporter`,
and `metrics-diagnostics`. **Never** use 0644 on SMTP, ACME, JWT, API
tokens, passwords or host pairing keys.

Network boundaries to retain:

- Caddy uses the **infra** egress gateway for Cloudflare DNS-01 (its
  account-directory bridge is internal). The recovery overlay pins the
  default via `gw_priority: 100`.
- LLDAP uses **account-ui** egress for Resend SMTP; bind its raw admin
  listener only to `127.0.0.1:17170`, and expose browser pages only
  behind the private Caddy route.
- Authelia's Resend connection uses **authelia-mail-egress** with an
  explicit gateway priority, without joining infra or publishing a port.
- Broker/API retain private account-directory and pc-control network
  isolation; never give browser services the Docker socket.

`bash scripts/deploy-ui.sh --plan` now recognizes both gateway Caddyfile
variants and preserves the Authelia SMTP overlay when already running.
It updates only the selected `portal` and/or `pc-control` service.
Authelia logs may retain an old `AUTHELIA_CONFIG` warning until that
container is next intentionally recreated using current Compose; the
unsupported environment variable is removed from repository config.

## Backup and restore

First run `sudo bash scripts/backup.sh --plan` to verify the Compose project and number of running containers **without any outage or archive**. Then, in a planned maintenance window, run `sudo bash scripts/backup.sh --offline`. It stops **all running containers labeled with this checkout's HomeAway Compose project**, including optional Caddy/Authelia, computer control, LLDAP and account broker services (if deployed), before archiving their data. Previously running containers are restarted in an exit trap even if the archive step fails; restart failures are reported as errors. **DNS, VPN, login and monitoring may all be temporarily unavailable.** Root-owned tar archives go to `/var/backups/homeawayfromhome/` mode 0600 with SHA-256 checksums.

The backup includes `.env`, `secrets/` and `data/` (including the account directory and Authelia SQLite if present).

**Phase 2 host-state coverage is NOT included:** This script does not archive `/etc/homeaway-pcctl/hosts.json`, `/home/pcctl/.ssh` and other host-side pcctl credentials/trust, `/var/lib/homeaway-pcinventory/` draft/retirement/audit metadata, or installed systemd unit/socket state. It stops only Compose containers; the independent host agents are not quiesced by it. A Compose backup alone cannot restore the active PC inventory and pairing guarantees to a replacement Pi. Plan an encrypted off-device host-state backup, safe snapshot coordination and a tested restore **before** relying on Phase 2 as disaster-recovery-ready. Do not copy these sensitive resources into the Git repository. See [roadmap](ROADMAP.md) and the Phase 4 planning spec. The project selection follows Docker Compose's resolved project name. **Any HomeAway service deliberately started under another Compose project or outside Compose is outside this script's stop scope**; do not claim a consistent snapshot of those services. After a new account-backend migration, verify an off-device encrypted backup and perform a supervised isolated restore; a successful archive is not by itself a recovery test.

**The archive contains WireGuard private keys, peers, Pi-hole admin password, DNS query history and .env. Encrypt it and move it off the Pi.** A backup exclusively on the Pi will not save you from an SSD failure.

Example off-device encrypted copy (requires an independent age recipient/key management setup):
```bash
sudo age -r 'age1YOUR_BACKUP_RECIPIENT' -o /safe-location/backup.tar.gz.age /var/backups/homeawayfromhome/backup-YYYYMMDDTHHMMSSZ.tar.gz
```
Do not invent or commit private encryption keys. Test decryption/restore with a disposable machine or spare storage.

**Manual restore onto a clean host:**
1. Restore Pi OS, install Docker/Compose and clone this repository.
2. Validate the archive: `sha256sum -c backup.tar.gz.sha256`; `tar -tzf backup.tar.gz`. Only use trusted archives.
3. With the stack **stopped**, extract to the project root as root so `.env`, `secrets/`, and `data/` retain file ownership and permissions; do not overwrite a live deployment. Review settings against the new host IP, current domain, Docker bridge and WAN rules.
4. Run `bash scripts/doctor.sh`, `docker compose config -q`, start core services, and test both DNS and an existing VPN peer. Check update compatibility before changing image versions.
5. Restore router DHCP DNS last. Revoke/regenerate VPN peer keys if the archive was ever exposed.

## Draft encrypted full-state backup

The existing `scripts/backup.sh` remains the supported Docker-data backup.
The [encrypted full-state backup guide](ENCRYPTED-FULL-BACKUP.md) describes
a first operator-tested encrypted backup and the still-outstanding isolated restore test.
Its read-only preview is `sudo bash scripts/backup-full.sh --plan`.
Its outage-causing `--apply` is an explicitly supervised operator operation,
not a routine or scheduled task. Keep the recovery identity off-device,
review the preflight and verify service recovery each time. A successful
backup and decrypt/listing are not a full clean-host restore test. The encrypted output must still be
copied off the Pi; an on-device archive is not disaster recovery.

## Current HTTPS production deployment

The supported application domain is `homeawayfromhome.house`. Its three private LAN/VPN-only HTTPS endpoints are `home`, `auth` and `metrics` on port 8443. The **canonical Compose stack** for control/UI work appends `compose.production.yaml` after `compose.yaml`, `compose.control.yaml`, `compose.accounts.yaml`, and `compose.computers.yaml`. Do not use historical `compose.dns01-production.yaml` or `compose.phase3-domain.yaml` for routine updates. See [production consolidation and rollback](PRODUCTION-HOUSE-ONLY.md).

`scripts/deploy-ui.sh` checks that the live gateway is using `Caddyfile.production` before touching portal or pc-control. `scripts/update.sh` now updates only core Pi-hole/WireGuard, not the portal. Do not run an unscoped Compose up command on the production project.

## Targeted HomeAway UI releases (no DNS/VPN restart)

Use the dedicated, **operator-triggered** helper for changes to the HomeAway
overview/architecture (`portal`) and authenticated Computers/Users interface
(`pc-control`). This is intentionally separate from `scripts/update.sh`,
which updates core **Pi-hole and WireGuard** and requires a planned backup.

From the existing `~/HomeAwayFromHome` Production checkout, as the **normal Pi
login user** (do not prefix the script itself with `sudo`):

```bash
bash scripts/deploy-ui.sh --plan
bash scripts/deploy-ui.sh --apply

# Smaller deployments when just one frontend changed:
bash scripts/deploy-ui.sh --apply --services portal
bash scripts/deploy-ui.sh --apply --services pc-control
```

The preview validates the resolved canonical five-overlay Compose configuration, checks
the exact project name and confirms both target containers are already running.
It does **not fetch**, alter files, start/stop or rebuild anything. It reports
the *last fetched* origin/Production ref; that may be stale until an apply.
The apply step does `git fetch origin`, checks fast-forward ancestry, updates
the clean `Production` checkout, revalidates Compose, and runs only:

```bash
sudo docker compose -f compose.yaml -f compose.control.yaml \
  -f compose.accounts.yaml -f compose.computers.yaml \
  -f compose.production.yaml \
  --profile control --profile accounts --profile metrics \
  up -d --no-deps --build portal pc-control
```

The script **refuses** a dirty checkout, any branch other than `Production`,
unexpected Compose project names, invalid configuration or a target UI service
that isn't already running. It never installs host agents, changes secrets,
invokes a full-stack `up`, performs a database migration, pulls images for
DNS/VPN, or automatically takes a backup. Normal image-reconciliation behavior
can briefly interrupt the selected UI page(s). The result check verifies that
the requested containers are running, **not** that every browser workflow is
healthy.

After `--apply`, browse `https://home.homeawayfromhome.house:8443/`,
`/architecture/`, and `/control/` from LAN/VPN. Confirm that authenticated
computer controls, role-gated Users/Computers and the existing iOS Shortcut
still work. For rollback after a bad UI release, stop and inspect the
specific container's logs and the previous Production commit; choose a
supervised rollback rather than letting the helper reset Git history or touch
unrelated containers. If there is no clean Production checkout or if
Compose service topology changes, review and apply those changes manually.

## Updates

Pin image tags in Compose. Read official release notes and security advisories, review diff, then:
```bash
sudo bash scripts/backup.sh --offline
bash scripts/update.sh --apply
bash scripts/smoke.sh
```

The update script only updates core services; metrics stay opt-in. To update Grafana/VictoriaMetrics after a backup (intake image separately if changed):
```bash
docker compose --profile metrics pull grafana victoria-metrics
docker compose --profile metrics up -d grafana victoria-metrics
```

Avoid blind watchtower updates. Review `docker compose logs --tail=150` and test on a noncritical client before re-enabling household-wide DNS.

## Diagnosing failures

- **Pi-hole won't start:** `sudo ss -luntp | grep ':53'`, `docker compose logs pihole`; stop an old DNS service *only if identified*. Check Pi IP exists on host.
- **DNS works on Pi but not on clients:** router DHCP DNS settings, client IPv6/DoH override, LAN isolation, Docker published host IP, and firewall.
- **VPN handshakes absent:** DNS A record, public WAN IP vs CGNAT, router UDP forwarding to static Pi IP, `docker compose logs wg-easy`, `wg show`.
- **VPN connects but no LAN/RDP:** peer AllowedIPs, Windows Firewall, duplicate subnets (phone's visited LAN vs home LAN), routing/NAT, and RDP service.
- **Pi-hole DNS through VPN fails:** peer DNS address, tunnel route for PI_LAN_IP, UDP/TCP port 53, container-to-host reachability; confirm Pi-hole query log.
- **Portal says manager reachable:** this only indicates TCP 51821 listening, *not* a WireGuard tunnel. Inspect `wg show`.

## Extensibility

This repo is an infrastructure contract, not a monolithic platform. Add service profiles and tests, keep attack surface small, require separate least-privilege authentication for any web-admin automation, and use existing native APIs carefully. The portal can grow read-only metrics without access to Docker or VPN private keys.

## Pi host and Windows telemetry freshness (optional monitoring profile)

The metrics profile includes a pinned **Node Exporter v1.12.1**, scraping the Pi's read-only
`/proc` and `/sys` from the Docker bridge. It is deliberately **not** in the host
network or PID namespace, has no LAN port, no Docker socket, no secrets and no
read-only mount of the host root. It exposes CPU activity, load, memory, kernel
thermal zones and disk activity. The actual filesystem containing VictoriaMetrics
is monitored separately using `vm_free_disk_space_bytes`. Its free bytes may
describe an attached SSD rather than the Pi OS microSD; never call it whole-Pi
free space.

Enable this exporter on an already-running Pi:

```bash
cd ~/HomeAwayFromHome
git status --short  # Review changes first; do not switch over local edits.
git fetch origin
git switch Production
git merge --ff-only origin/Production
sudo docker compose --profile metrics up -d pi-node-exporter
sudo docker compose --profile metrics up -d --no-deps --force-recreate victoria-metrics
sudo bash scripts/verify-pi-health.sh main-desktop
```

The VictoriaMetrics recreation reloads its scraper configuration but preserves
its existing bind-mounted history. It does not recreate Pi-hole, wg-easy or
the Windows collector. The new **HomeAway · System Health** dashboard is
provisioned from `grafana/dashboards/system-health.json`; the Grafana file
provider refreshes its dashboard files automatically.

The Windows *last observed sample age* is only available if there has been
at least one reading within the past 24 hours. A stale sample proves no newer
reading reached VictoriaMetrics, **not** that Windows crashed. Sleep, power off,
LAN outage, exporter authentication and collector failure require separate checks.

No remote alerting/notification policy is configured by this addition.

