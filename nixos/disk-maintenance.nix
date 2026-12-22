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
in
{
  environment.systemPackages = [ pkgs.cargo-sweep ];

  environment.sessionVariables = {
    SCCACHE_CACHE_SIZE = "20G";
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

  services.journald.settings.Journal = {
    SystemMaxUse = "500M";
  };

  systemd.coredump.settings.Coredump = {
    MaxUse = "200M";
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
  };
}
