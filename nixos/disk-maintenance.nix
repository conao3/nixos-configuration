{
  lib,
  pkgs,
  ...
}:
let
  cargoSweepScript = pkgs.writeShellScript "cargo-sweep-ghq" ''
    set -uo pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.cargo
        pkgs.cargo-sweep
      ]
    }
    if [ -d "$HOME/ghq" ]; then
      cargo-sweep sweep --time 14 --recursive "$HOME/ghq"
    fi
  '';

  cleanupAgentScratchScript = pkgs.writeShellScript "cleanup-agent-scratch" ''
    set -uo pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.findutils
      ]
    }
    if [ -d /tmp/claude-1000 ]; then
      find /tmp/claude-1000 -mindepth 2 -maxdepth 2 -type d -mtime +7 -exec rm -rf {} + 2>/dev/null || true
    fi
    if [ -d "$HOME/agent-hub/.claude-dev/scratch" ]; then
      find "$HOME/agent-hub/.claude-dev/scratch" -mindepth 1 -maxdepth 1 -mtime +14 -exec rm -rf {} + 2>/dev/null || true
    fi
    if [ -d "$HOME/ghq" ]; then
      find "$HOME/ghq" -maxdepth 5 -path '*/.claude-dev/scratch' -type d -print0 2>/dev/null \
        | while IFS= read -r -d "" dir; do
          find "$dir" -mindepth 1 -maxdepth 1 -mtime +14 -exec rm -rf {} + 2>/dev/null || true
        done
    fi
  '';

  cleanupPkgCachesScript = pkgs.writeShellScript "cleanup-pkg-caches" ''
    set -uo pipefail
    export PATH="/etc/profiles/per-user/$USER/bin:$HOME/.nix-profile/bin:/run/current-system/sw/bin:${
      lib.makeBinPath [ pkgs.coreutils ]
    }"
    if command -v pnpm >/dev/null 2>&1; then
      pnpm store prune || true
    fi
    if command -v uv >/dev/null 2>&1; then
      uv cache prune || true
    fi
    if command -v npm >/dev/null 2>&1; then
      npm cache clean --force || true
    fi
    if command -v go >/dev/null 2>&1; then
      go clean -cache || true
    fi
  '';

  diskAlertScript = pkgs.writeShellScript "disk-alert" ''
    set -eu -o pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.gawk
        pkgs.libnotify
      ]
    }
    state="$XDG_RUNTIME_DIR/disk-alert"
    mkdir -p "$state"
    now=$(date +%s)
    since() {
      if [ -f "$state/$1" ]; then echo $((now - $(cat "$state/$1"))); else echo 99999999; fi
    }
    read -r pct avail < <(df -h --output=pcent,avail / | awk 'NR==2 { gsub(/%/, "", $1); print $1, $2 }')
    if [ "$pct" -ge 90 ] && [ "$(since notified-90)" -ge 21600 ]; then
      echo "$now" > "$state/notified-90"
      echo "$now" > "$state/notified-80"
      notify-send -u critical "Disk Alert (Critical)" "/ usage is ''${pct}% (avail: ''${avail})"
    elif [ "$pct" -ge 80 ] && [ "$(since notified-80)" -ge 86400 ]; then
      echo "$now" > "$state/notified-80"
      notify-send -u critical "Disk Alert" "/ usage is ''${pct}% (avail: ''${avail})"
    fi
  '';
in
{
  environment.systemPackages = [ pkgs.cargo-sweep ];

  environment.sessionVariables = {
    SCCACHE_CACHE_SIZE = "20G";
  };

  nix.settings = {
    min-free = 100 * 1024 * 1024 * 1024;
    max-free = 300 * 1024 * 1024 * 1024;
  };

  programs.nh = {
    enable = true;
    clean = {
      enable = true;
      dates = "daily";
      extraArgs = "--keep-since 3d --keep 5";
    };
  };

  virtualisation.docker = {
    autoPrune = {
      enable = true;
      dates = "weekly";
      persistent = true;
      randomizedDelaySec = "1h";
      flags = [
        "--all"
        "--filter=until=168h"
      ];
    };
    daemon.settings = {
      builder.gc = {
        enabled = true;
        defaultKeepStorage = "30GB";
        policy = [
          {
            keepStorage = "30GB";
            filter = [ "unused-for=168h" ];
          }
          {
            keepStorage = "50GB";
            all = true;
          }
        ];
      };
    };
  };

  boot.tmp.cleanOnBoot = true;

  systemd.tmpfiles.settings."10-tmp-age" = {
    "/tmp".q = {
      mode = "1777";
      user = "root";
      group = "root";
      age = "3d";
    };
    "/var/tmp".q = {
      mode = "1777";
      user = "root";
      group = "root";
      age = "14d";
    };
  };

  services.journald.settings.Journal = {
    SystemMaxUse = "500M";
    MaxRetentionSec = "14day";
  };

  systemd.coredump.settings.Coredump = {
    MaxUse = "200M";
    KeepFree = "10G";
  };

  systemd.user.services = {
    cargo-sweep = {
      description = "Sweep stale Cargo target artifacts under ~/ghq";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${cargoSweepScript}";
        Nice = 19;
        IOSchedulingClass = "idle";
        CPUSchedulingPolicy = "idle";
      };
    };

    cleanup-agent-scratch = {
      description = "Clean expired /tmp/claude-1000 and .claude-dev/scratch entries";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${cleanupAgentScratchScript}";
        Nice = 19;
        IOSchedulingClass = "idle";
      };
    };

    cleanup-pkg-caches = {
      description = "Prune pnpm, uv, npm, and Go build caches";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${cleanupPkgCachesScript}";
        Nice = 19;
        IOSchedulingClass = "idle";
      };
    };

    disk-alert = {
      description = "Notify when root filesystem usage exceeds threshold";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${diskAlertScript}";
      };
    };
  };

  systemd.user.timers = {
    cargo-sweep = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "weekly";
        Persistent = true;
        RandomizedDelaySec = "1h";
      };
    };

    cleanup-agent-scratch = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "daily";
        Persistent = true;
        RandomizedDelaySec = "30m";
      };
    };

    cleanup-pkg-caches = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "monthly";
        Persistent = true;
        RandomizedDelaySec = "2h";
      };
    };

    disk-alert = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "5min";
        OnUnitActiveSec = "1h";
      };
    };
  };
}
