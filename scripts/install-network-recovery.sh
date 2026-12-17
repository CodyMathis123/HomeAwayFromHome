#!/usr/bin/env bash
# Opt-in root-owned host recovery. No Compose or router changes.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mode="${1:---plan}"
worker=/usr/local/libexec/homeaway-network-recovery/network_recovery.py
unit=homeaway-network-recovery
case "$mode" in
  --plan|--apply|--status|--rollback) ;;
  *) echo "Usage: bash scripts/install-network-recovery.sh --plan|--apply|--status|--rollback" >&2; exit 2 ;;
esac
if [[ "$mode" == --status ]]; then
  systemctl status "$unit.timer" "$unit.service" --no-pager || true
  journalctl -u "$unit.service" -n 40 --no-pager || true
  exit 0
fi
if [[ "$mode" == --rollback ]]; then
  [[ "$EUID" == 0 ]] || { echo "Use sudo for --rollback" >&2; exit 1; }
  systemctl disable --now "$unit.timer"
  systemctl stop "$unit.service"
  rm -f "/etc/systemd/system/$unit.service" "/etc/systemd/system/$unit.timer" "$worker"
  systemctl daemon-reload
  echo "Recovery timer removed. Existing network attachments and data left unchanged."
  exit 0
fi
for cmd in docker ip dig curl python3 systemctl; do
  command -v "$cmd" >/dev/null || { echo "Missing dependency: $cmd" >&2; exit 1; }
done
for file in scripts/network_recovery.py "systemd/$unit.service" "systemd/$unit.timer"; do
  [[ -f "$root/$file" && ! -L "$root/$file" ]] || { echo "Missing/unsafe: $file" >&2; exit 1; }
done
echo "Canonical seven-overlay Production stack only."
echo "Checks every two minutes and at boot; only missing Pi-hole/Caddy infra endpoints can be repaired."
echo "No restarts, Docker daemon changes, port changes, router changes, or network deletion."
if [[ "$mode" == --plan ]]; then
  echo "Read-only preflight (use sudo if Docker access is restricted):"
  python3 -B "$root/scripts/network_recovery.py" --check
  exit 0
fi
[[ "$EUID" == 0 ]] || { echo "Use sudo for --apply" >&2; exit 1; }
# Do not enable on a noncanonical or already unhealthy deployment. Run the
# explicit read-only preflight first; no changes to the running stack.
python3 -B "$root/scripts/network_recovery.py" --check
# Stop the previous timer/service if reinstalling; don't run mutable checkout
# code as root on future boots. Install a root-owned independent copy.
if systemctl is-enabled --quiet "$unit.timer" 2>/dev/null; then
  systemctl stop "$unit.timer"
  systemctl stop "$unit.service"
fi
install -d -m 0755 -o root -g root "$(dirname "$worker")"
install -m 0644 -o root -g root "$root/scripts/network_recovery.py" "$worker"
for suffix in service timer; do
  install -m 0644 -o root -g root "$root/systemd/$unit.$suffix" "/etc/systemd/system/$unit.$suffix"
done
systemctl daemon-reload
systemctl enable --now "$unit.timer"
systemctl start "$unit.service"
echo "Recovery timer enabled. Check: sudo bash scripts/install-network-recovery.sh --status"
