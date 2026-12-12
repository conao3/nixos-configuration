#!/usr/bin/env bash
# Post-switch check: warn when a running T3 Code desktop app or server comes from a
# store path that /run/current-system no longer references. Patches in pkgs/t3code*.patch
# take effect only after that process restarts. Only warns, because `make switch` is often
# run from inside a T3 session that a restart would kill.
set -uo pipefail

current=$(nix-store -qR /run/current-system 2>/dev/null | grep -E -- '-t3code-[^/]*$' || true)
[ -n "$current" ] || exit 0

declare -A seen=()
while read -r pid args; do
  case "$args" in
    *--type=*) continue ;;
    */libexec/t3code/apps/desktop* | */libexec/t3code/apps/server/dist/bin.mjs*) ;;
    *) continue ;;
  esac
  path=$(grep -oE '/nix/store/[a-z0-9]{32}-t3code-[^/ ]+' <<<"$args" | head -n 1)
  [ -n "$path" ] || continue
  [ -z "${seen[$path]:-}" ] || continue
  seen[$path]=1
  if ! grep -qxF -- "$path" <<<"$current"; then
    case "$args" in
      */apps/desktop*) how="quit and reopen the T3 Code desktop app" ;;
      *) how="systemctl --user restart t3code-server" ;;
    esac
    printf 'WARNING: T3 Code (pid %s) runs an old build: %s\n         Restart to apply the current patches: %s\n' \
      "$pid" "$path" "$how" >&2
  fi
done < <(ps -eo pid=,args=)

exit 0
