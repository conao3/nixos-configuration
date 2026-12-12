#!/usr/bin/env bash
# Post-switch check: warn when the running T3 Code desktop app comes from a store path that
# /run/current-system no longer references. Patches in pkgs/t3code*.patch take effect only
# after the app restarts. The headless t3code-server is restarted by the switch itself.
set -uo pipefail

current=$(nix-store -qR /run/current-system 2>/dev/null | grep -E -- '-t3code-[^/]*$' || true)
[ -n "$current" ] || exit 0

declare -A seen=()
while read -r pid args; do
  case "$args" in
    *--type=*) continue ;;
    */libexec/t3code/apps/desktop) ;;
    *) continue ;;
  esac
  path=$(grep -oE '/nix/store/[a-z0-9]{32}-t3code-[^/ ]+' <<<"$args" | head -n 1)
  [ -n "$path" ] || continue
  [ -z "${seen[$path]:-}" ] || continue
  seen[$path]=1
  if ! grep -qxF -- "$path" <<<"$current"; then
    printf 'WARNING: T3 Code desktop (pid %s) runs an old build: %s\n         Quit and reopen the app to apply the current patches.\n' \
      "$pid" "$path" >&2
  fi
done < <(ps -eo pid=,args=)

exit 0
