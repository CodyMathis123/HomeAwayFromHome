#!/usr/bin/env bash
# Install a per-user management command; no system files or services change.
set -euo pipefail
usage() { echo "Usage: bash scripts/install-homeaway-command.sh --plan|--apply" >&2; }
[[ $# == 1 ]] || { usage; exit 2; }
mode="$1"
[[ "$mode" == --plan || "$mode" == --apply ]] || { usage; exit 2; }
[[ "$EUID" != 0 ]] || { echo "Run as your regular login user, not root." >&2; exit 2; }
root="$(cd "$(dirname "$0")/.." && pwd -P)"
script="$root/scripts/homeaway.py"
target="$HOME/.local/bin/homeaway"
completion_source="$root/scripts/homeaway-completion.bash"
completion_dir="${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion}/completions"
completion_target="$completion_dir/homeaway"
[[ -f "$script" && ! -L "$script" && -f "$root/compose.yaml" ]] || {
  echo "ERROR: Not a HomeAway checkout." >&2; exit 1;
}
[[ -f "$completion_source" && ! -L "$completion_source" ]] || {
  echo "ERROR: Missing HomeAway Bash completion file." >&2; exit 1;
}
if [[ -e "$completion_target" || -L "$completion_target" ]]; then
  [[ -f "$completion_target" && ! -L "$completion_target" ]] && grep -Fxq '# homeaway-managed-completion' "$completion_target" ||
    { echo "ERROR: Existing unrecognized HomeAway completion; refusing to overwrite." >&2; exit 1; }
fi
command -v python3 >/dev/null || { echo "ERROR: python3 is required." >&2; exit 1; }
if [[ -e "$target" || -L "$target" ]]; then
  [[ -f "$target" && ! -L "$target" ]] && grep -Fq '# homeaway-managed-command' "$target" ||
    { echo "ERROR: Existing unrecognized command; refusing to overwrite." >&2; exit 1; }
fi
printf 'Repo: %s\nCommand: %s\nBash completion: %s\nNo services or credentials will change.\n' "$root" "$target" "$completion_target"
if [[ "$mode" == --plan ]]; then
  echo "PLAN ONLY: rerun with --apply to install for this user."
  exit 0
fi
mkdir -p -- "$HOME/.local/bin" "$completion_dir"
printf -v quoted '%q' "$script"
tmp="$(mktemp "$HOME/.local/bin/.homeaway.XXXXXXXX")"
completion_tmp=""
trap 'rm -f -- "$tmp"; if [[ -n "$completion_tmp" ]]; then rm -f -- "$completion_tmp"; fi' EXIT
completion_tmp="$(mktemp "$completion_dir/.homeaway.XXXXXXXX")"
cp -- "$completion_source" "$completion_tmp"
chmod 0644 "$completion_tmp"
printf '#!/bin/bash\n# homeaway-managed-command\nif [[ $EUID == 0 ]]; then echo "Run as your regular login user." >&2; exit 2; fi\nexec /usr/bin/python3 %s "$@"\n' "$quoted" > "$tmp"
chmod 0755 "$tmp"
mv -f -- "$tmp" "$target"
mv -f -- "$completion_tmp" "$completion_target"
trap - EXIT
echo "Installed $target and Bash completion; no services restarted."
printf 'Activate in the current Bash shell: source %q\n' "$completion_target"
echo 'If needed, add $HOME/.local/bin to PATH, or invoke the command by its full path.'
