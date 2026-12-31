{
  pkgs,
  ...
}:
{
  systemd.user.services = {
    kill-orphan-vitest = {
      description = "Kill orphaned (PPID=1) or long-running (>30min) vitest processes";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "kill-orphan-vitest" ''
          set -uo pipefail
          MAX_ETIME=1800
          for pid in $(${pkgs.procps}/bin/pgrep -f 'node_modules/\.bin/vitest run' || true); do
            ppid=$(${pkgs.procps}/bin/ps -o ppid= -p "$pid" 2>/dev/null | ${pkgs.coreutils}/bin/tr -d ' ')
            etime=$(${pkgs.procps}/bin/ps -o etimes= -p "$pid" 2>/dev/null | ${pkgs.coreutils}/bin/tr -d ' ')
            [ "$ppid" = 1 ] || { [ -n "$etime" ] && [ "$etime" -gt "$MAX_ETIME" ]; } || continue
            ${pkgs.procps}/bin/pkill -9 -P "$pid" || true
            kill -9 "$pid" 2>/dev/null || true
          done
          for pid in $(${pkgs.procps}/bin/pgrep -f 'vitest/dist/workers/forks\.js' || true); do
            ppid=$(${pkgs.procps}/bin/ps -o ppid= -p "$pid" 2>/dev/null | ${pkgs.coreutils}/bin/tr -d ' ')
            etime=$(${pkgs.procps}/bin/ps -o etimes= -p "$pid" 2>/dev/null | ${pkgs.coreutils}/bin/tr -d ' ')
            [ "$ppid" = 1 ] || { [ -n "$etime" ] && [ "$etime" -gt "$MAX_ETIME" ]; } || continue
            kill -9 "$pid" 2>/dev/null || true
          done
        ''}";
      };
    };

    kill-orphan-portless = {
      description = "Kill orphaned (PPID=1) portless CLI wrappers (skip system portless-proxy)";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "kill-orphan-portless" ''
          set -uo pipefail
          my_uid=$(${pkgs.coreutils}/bin/id -u)
          for pid in $(${pkgs.procps}/bin/pgrep -u "$my_uid" -f 'portless/dist/cli\.js' || true); do
            ppid=$(${pkgs.procps}/bin/ps -o ppid= -p "$pid" 2>/dev/null | ${pkgs.coreutils}/bin/tr -d ' ')
            [ "$ppid" = 1 ] || continue
            if ${pkgs.gnugrep}/bin/grep -q '/portless-proxy\.service$' "/proc/$pid/cgroup" 2>/dev/null; then
              continue
            fi
            ${pkgs.procps}/bin/pkill -9 -P "$pid" || true
            kill -9 "$pid" 2>/dev/null || true
          done
        ''}";
      };
    };

    kill-orphan-lean = {
      description = "Kill orphaned (PPID=1) lean --run processes";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "kill-orphan-lean" ''
          set -uo pipefail
          my_uid=$(${pkgs.coreutils}/bin/id -u)
          for pid in $(${pkgs.procps}/bin/pgrep -u "$my_uid" -f 'lean --run' || true); do
            ppid=$(${pkgs.procps}/bin/ps -o ppid= -p "$pid" 2>/dev/null | ${pkgs.coreutils}/bin/tr -d ' ')
            [ "$ppid" = 1 ] || continue
            ${pkgs.procps}/bin/pkill -9 -P "$pid" || true
            kill -9 "$pid" 2>/dev/null || true
          done
        ''}";
      };
    };

    cleanup-empty-t3code-slices = {
      description = "Stop empty app-t3code-agents slices to prevent systemd-oomd polling overhead";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "cleanup-empty-t3code-slices" ''
          set -uo pipefail
          my_uid=$(${pkgs.coreutils}/bin/id -u)
          now=$(${pkgs.coreutils}/bin/date +%s)
          base="/sys/fs/cgroup/user.slice/user-$my_uid.slice/user@$my_uid.service/app.slice/app-t3code.slice/app-t3code-agents.slice"
          empty=()
          while read -r unit _; do
            [ -n "$unit" ] || continue
            p="$base/$unit"
            if [ -d "$p" ]; then
              mtime=$(${pkgs.coreutils}/bin/stat -c %Y "$p" 2>/dev/null || echo "$now")
              [ $((now - mtime)) -ge 60 ] || continue
              procs=$(${pkgs.findutils}/bin/find "$p" -name cgroup.procs -exec ${pkgs.coreutils}/bin/cat {} + 2>/dev/null | ${pkgs.coreutils}/bin/wc -l)
              [ "$procs" -eq 0 ] || continue
            fi
            empty+=("$unit")
          done < <(${pkgs.systemd}/bin/systemctl --user list-units 'app-t3code-agents-*.slice' --state=active --no-legend --no-pager)
          if [ "''${#empty[@]}" -gt 0 ]; then
            ${pkgs.systemd}/bin/systemctl --user stop "''${empty[@]}"
          fi
        ''}";
      };
    };
  };

  systemd.user.timers = {
    kill-orphan-vitest = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "5min";
        OnUnitActiveSec = "5min";
      };
    };

    kill-orphan-portless = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "5min";
        OnUnitActiveSec = "5min";
      };
    };

    kill-orphan-lean = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "5min";
        OnUnitActiveSec = "5min";
      };
    };

    cleanup-empty-t3code-slices = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "5min";
        OnUnitActiveSec = "5min";
      };
    };
  };
}
