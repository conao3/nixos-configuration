{
  config,
  lib,
  pkgs,
  ...
}:
let
  hostName = config.networking.hostName;
  isHelios = hostName == "conao-nixos-helios";

  # Sends a desktop notification locally (best-effort) and, on helios,
  # forwards it to conao-nixos-eos over Tailscale SSH so headless alerts reach the user.
  # Exits 0 on helios only if remote delivery to eos succeeded (for retry logic).
  diskNotifyScript = pkgs.writeShellScript "disk-notify" ''
    set -uo pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.libnotify
        pkgs.openssh
      ]
    }
    urgency="''${1:-normal}"
    case "$urgency" in
      low | normal | critical) ;;
      *) urgency="normal" ;;
    esac
    title="''${2:-Disk Maintenance}"
    body="''${3:-}"

    printf '[disk-maintenance][%s] %s: %s\n' "$urgency" "$title" "$body" >&2
    notify-send -u "$urgency" -- "$title" "$body" 2>/dev/null || true

    ${lib.optionalString isHelios ''
      remote_rc=0
      printf '%s\n%s\n' "$title" "$body" \
        | ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new conao-nixos-eos \
          "IFS= read -r _t; IFS= read -r _b; DBUS_SESSION_BUS_ADDRESS=\"unix:path=/run/user/\$(id -u)/bus\" /run/current-system/sw/bin/notify-send -u $urgency -- \"\$_t\" \"\$_b\"" \
          2>/dev/null || remote_rc=$?
      exit "$remote_rc"
    ''}
  '';

  cargoSweepScript = pkgs.writeShellScript "cargo-sweep-ghq" ''
    set -uo pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.cargo
        pkgs.cargo-clean-all
      ]
    }
    if [ -d "$HOME/ghq" ]; then
      cargo-clean-all --yes --keep-days 14 "$HOME/ghq"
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

    safe_rm() {
      local target="$1"
      chmod -R u+w "$target" 2>/dev/null || true
      rm -rf "$target" 2>/dev/null || true
    }

    if [ -d /tmp/claude-1000 ]; then
      while IFS= read -r -d "" entry; do
        safe_rm "$entry"
      done < <(find /tmp/claude-1000 -mindepth 2 -maxdepth 2 -type d -mtime +7 -print0 2>/dev/null)
    fi

    if [ -d "$HOME/agent-hub/.claude-dev/scratch" ]; then
      while IFS= read -r -d "" entry; do
        safe_rm "$entry"
      done < <(find "$HOME/agent-hub/.claude-dev/scratch" -mindepth 1 -maxdepth 1 -mtime +14 -print0 2>/dev/null)
    fi

    if [ -d "$HOME/ghq" ]; then
      find "$HOME/ghq" -maxdepth 5 -path '*/.claude-dev/scratch' -type d -print0 2>/dev/null \
        | while IFS= read -r -d "" dir; do
          while IFS= read -r -d "" entry; do
            safe_rm "$entry"
          done < <(find "$dir" -mindepth 1 -maxdepth 1 -mtime +14 -print0 2>/dev/null)
        done
    fi

    if [ -d "$HOME/.t3/userdata/logs" ]; then
      find "$HOME/.t3/userdata/logs" -type f -mtime +190 -delete 2>/dev/null || true
    fi
  '';

  cleanupPkgCachesScript = pkgs.writeShellScript "cleanup-pkg-caches" ''
    set -uo pipefail
    export PATH="/etc/profiles/per-user/$USER/bin:$HOME/.nix-profile/bin:/run/current-system/sw/bin:${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.findutils
        pkgs.python3
      ]
    }"

    prune_old_cache_dir() {
      local dir="$1"
      local days="$2"
      if [ -d "$dir" ]; then
        find "$dir" -type f -mtime +"$days" -delete 2>/dev/null || true
        find "$dir" -mindepth 1 -type d -empty -delete 2>/dev/null || true
      fi
    }

    if command -v pnpm >/dev/null 2>&1; then
      pnpm store prune || true
    fi
    if command -v npm >/dev/null 2>&1; then
      npm cache clean --force || true
    fi
    if command -v go >/dev/null 2>&1; then
      go clean -cache || true
    fi

    # Tools often invoked inside nix develop shells may not be on global PATH;
    # fall back to age-based cache pruning when the CLI is absent.
    if command -v uv >/dev/null 2>&1; then
      uv cache prune || true
    else
      prune_old_cache_dir "$HOME/.cache/uv" 30
    fi

    if command -v bun >/dev/null 2>&1; then
      bun pm cache rm || true
    else
      prune_old_cache_dir "$HOME/.cache/.bun/install" 30
      prune_old_cache_dir "$HOME/.cache/bun" 30
    fi

    if command -v yarn >/dev/null 2>&1; then
      yarn cache clean || true
    else
      prune_old_cache_dir "$HOME/.cache/yarn" 30
    fi

    prune_old_cache_dir "$HOME/.cache/nix/tarball-cache" 30
    prune_old_cache_dir "$HOME/.cache/nix/gitv3" 30

    # Remove stale Next.js .next build caches untouched for >30 days.
    for root in "$HOME/ghq" "$HOME/dev"; do
      [ -d "$root" ] || continue
      find "$root" -maxdepth 5 -name .next -type d -prune -print0 2>/dev/null \
        | while IFS= read -r -d "" next_dir; do
          if [ -z "$(find "$next_dir" -mtime -30 -print -quit 2>/dev/null)" ]; then
            chmod -R u+w "$next_dir" 2>/dev/null || true
            rm -rf "$next_dir" 2>/dev/null || true
          fi
        done
    done

    # Empty Trash entries older than 30 days.
    python3 - <<'PY'
    import os, shutil, stat, time

    trash_root = os.path.expanduser("~/.local/share/Trash")
    info_dir = os.path.join(trash_root, "info")
    files_dir = os.path.join(trash_root, "files")
    cutoff = time.time() - 30 * 86400

    def force_rm(path):
      if not os.path.lexists(path):
        return
      if os.path.islink(path) or not os.path.isdir(path):
        try:
          os.unlink(path)
        except OSError:
          pass
        return
      for dirpath, dirnames, filenames in os.walk(path):
        try:
          os.chmod(dirpath, os.stat(dirpath).st_mode | stat.S_IWUSR)
        except OSError:
          pass
        for name in filenames:
          fp = os.path.join(dirpath, name)
          if not os.path.islink(fp):
            try:
              os.chmod(fp, os.stat(fp).st_mode | stat.S_IWUSR)
            except OSError:
              pass
      shutil.rmtree(path, ignore_errors=True)

    if os.path.isdir(info_dir):
      for entry in os.scandir(info_dir):
        if not entry.name.endswith(".trashinfo"):
          continue
        try:
          if entry.stat(follow_symlinks=False).st_mtime < cutoff:
            item_name = entry.name[:-len(".trashinfo")]
            force_rm(os.path.join(files_dir, item_name))
            force_rm(entry.path)
        except OSError:
          pass
    PY
  '';

  auditLargeDevDirsScript = pkgs.writeShellScript "audit-large-dev-dirs" ''
    set -uo pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.python3
      ]
    }
    python3 - "${hostName}" "${diskNotifyScript}" <<'PY'
    import os, subprocess, sys, time

    host = sys.argv[1]
    notify_bin = sys.argv[2]
    now = time.time()
    age_sec = 14 * 86400
    min_bytes = 5 * 1024 * 1024 * 1024
    ghq_root = os.path.expanduser("~/ghq")
    state_dir = os.path.expanduser("~/.local/state/disk-maintenance")
    os.makedirs(state_dir, exist_ok=True)
    report_path = os.path.join(state_dir, "large-dev-dirs.txt")

    findings = []
    if os.path.isdir(ghq_root):
      for dirpath, dirnames, _ in os.walk(ghq_root):
        rel = os.path.relpath(dirpath, ghq_root)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if depth > 4:
          dirnames[:] = []
          continue
        if ".claude-dev" in dirnames:
          cdev = os.path.join(dirpath, ".claude-dev")
          dirnames.remove(".claude-dev")
          try:
            entries = list(os.scandir(cdev))
          except OSError:
            continue
          for entry in entries:
            if entry.name == "scratch" or not entry.is_dir(follow_symlinks=False):
              continue
            try:
              st = entry.stat(follow_symlinks=False)
            except OSError:
              continue
            if now - st.st_mtime < age_sec:
              continue
            try:
              out = subprocess.check_output(["du", "-sb", entry.path], stderr=subprocess.DEVNULL).decode().split()[0]
              sz = int(out)
            except Exception:
              continue
            if sz >= min_bytes:
              findings.append((sz, int((now - st.st_mtime) // 86400), entry.path))

    findings.sort(reverse=True)
    lines = [f"# Large stale .claude-dev dirs (>5 GiB, >14d) on {host} at {time.strftime('%Y-%m-%d %H:%M:%S')}"]
    for sz, days, path in findings:
      lines.append(f"{sz / 1024**3:7.2f} GiB  ({days:3d}d old)  {path}")
    with open(report_path, "w") as f:
      f.write("\n".join(lines) + "\n")

    if findings:
      total_gib = sum(x[0] for x in findings) / 1024**3
      top = ", ".join(f"{os.path.relpath(p, os.path.expanduser('~'))} ({sz/1024**3:.1f}G)" for sz, _, p in findings[:3])
      title = f"Stale .claude-dev Alert [{host}]"
      body = f"{len(findings)} dir(s), {total_gib:.1f} GiB total: {top}"
      subprocess.run([notify_bin, "normal", title, body], check=False)
    PY
  '';

  pruneNixGcrootsScript = pkgs.writeShellScript "prune-nix-gcroots" ''
    set -uo pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.python3
      ]
    }
    python3 - "${hostName}" <<'PY'
    import os, sys, time

    host = sys.argv[1]
    auto_dir = "/nix/var/nix/gcroots/auto"
    home = os.path.expanduser("~")
    uid = os.getuid()
    now = time.time()
    state_dir = os.path.expanduser("~/.local/state/disk-maintenance")
    os.makedirs(state_dir, exist_ok=True)
    report_path = os.path.join(state_dir, "nix-gcroots-audit.txt")

    removed = []
    stale_audit = []

    if os.path.isdir(auto_dir):
      for name in os.listdir(auto_dir):
        link_path = os.path.join(auto_dir, name)
        try:
          target = os.readlink(link_path)
        except OSError:
          continue
        if not os.path.lexists(target):
          continue
        if target.startswith("/nix/var/nix/profiles/") or target.startswith("/nix/var/nix/gcroots/"):
          continue
        if any(keep in target for keep in ("current-home", ".rustup", "rust-analyzer", "nixos-configuration")):
          continue
        try:
          st = os.lstat(target)
        except OSError:
          continue
        if st.st_uid != uid or not os.path.islink(target):
          continue
        real = os.path.realpath(target)
        if not real.startswith("/nix/store/"):
          continue

        age_days = (now - st.st_mtime) / 86400.0
        base = os.path.basename(target)
        in_repos = target.startswith(os.path.join(home, "ghq") + "/") or target.startswith(os.path.join(home, "dev") + "/")

        should_remove = False
        reason = ""
        if target.startswith("/tmp/") and age_days > 7:
          should_remove = True
          reason = f"tmp>{int(age_days)}d"
        elif in_repos and (base == "result" or base.startswith("result-")) and age_days > 60:
          should_remove = True
          reason = f"result>{int(age_days)}d"
        elif in_repos and "/.direnv/" in target and age_days > 90:
          should_remove = True
          reason = f"direnv>{int(age_days)}d"

        if should_remove:
          try:
            os.unlink(target)
            removed.append((reason, target))
          except OSError:
            pass
        elif age_days > 60:
          stale_audit.append((int(age_days), target))

    stale_audit.sort(reverse=True)
    lines = [
      f"# Nix auto gcroots prune/audit on {host} at {time.strftime('%Y-%m-%d %H:%M:%S')}",
      f"# Auto-unlinked: {len(removed)}, Remaining >60d: {len(stale_audit)}",
    ]
    for reason, t in removed:
      lines.append(f"REMOVED [{reason}] {t}")
    for days, t in stale_audit:
      lines.append(f"STALE   [{days:3d}d] {t}")
    with open(report_path, "w") as f:
      f.write("\n".join(lines) + "\n")
    print(f"prune-nix-gcroots: removed={len(removed)} stale_gt_60d={len(stale_audit)}")
    PY
  '';

  diskAlertScript = pkgs.writeShellScript "disk-alert" ''
    set -eu -o pipefail
    export PATH=${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.gawk
      ]
    }
    state="$XDG_RUNTIME_DIR/disk-alert"
    mkdir -p "$state"
    now=$(date +%s)
    since() {
      if [ -f "$state/$1" ]; then echo $((now - $(cat "$state/$1"))); else echo 99999999; fi
    }
    read -r pct avail < <(df -h --output=pcent,avail / | awk 'NR==2 { gsub(/%/, "", $1); print $1, $2 }')

    level=""
    interval=0
    title=""
    if [ "$pct" -ge 90 ]; then
      level="90"
      interval=21600
      title="Disk Alert (Critical) [${hostName}]"
    elif [ "$pct" -ge 80 ]; then
      level="80"
      interval=86400
      title="Disk Alert [${hostName}]"
    else
      exit 0
    fi

    body="/ usage is ''${pct}% (avail: ''${avail})"
    stamp_key="${if isHelios then "remote-notified" else "notified"}-$level"
    if [ "$(since "$stamp_key")" -ge "$interval" ]; then
      mkdir -p "$HOME/.local/state/disk-maintenance"
      printf '%s %s %s\n' "$(date -Iseconds)" "$title" "$body" > "$HOME/.local/state/disk-maintenance/last-disk-alert.txt"
      if ${diskNotifyScript} critical "$title" "$body"; then
        echo "$now" > "$state/$stamp_key"
        if [ "$level" = "90" ]; then
          echo "$now" > "$state/${if isHelios then "remote-notified" else "notified"}-80"
        fi
      fi
    fi
  '';
in
{
  environment.systemPackages = [
    pkgs.cargo-clean-all
    pkgs.libnotify
  ];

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
    MaxRetentionSec = "190day";
    Storage = "persistent";
  };

  systemd.coredump.settings.Coredump = {
    MaxUse = "200M";
    KeepFree = "10G";
  };

  systemd.user.services = {
    archive-board-journal = lib.mkIf isHelios {
      description = "Archive board messages independently of journal size limits";
      unitConfig.ConditionUser = "conao";
      path = [
        pkgs.coreutils
        pkgs.diffutils
        pkgs.gzip
        pkgs.systemd
      ];
      serviceConfig = {
        Type = "oneshot";
        UMask = "0077";
      };
      script = ''
        set -euo pipefail
        dir="''${XDG_STATE_HOME:-$HOME/.local/state}/agent-board/journal"
        mkdir -p "$dir"
        cd "$dir"
        if test -f cursor; then cp cursor next; else rm -f next; fi
        journalctl --user-unit=agent-board-server.service --no-pager --quiet \
          --cursor-file=next -o json | gzip -c > batch.tmp
        if test -s next && ! cmp -s cursor next; then
          mv batch.tmp "$(date -u +%Y%m%dT%H%M%S%NZ).jsonl.gz"
          mv next cursor
        fi
      '';
    };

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
      description = "Clean expired /tmp/claude-1000, .claude-dev/scratch, and old T3 logs";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${cleanupAgentScratchScript}";
        Nice = 19;
        IOSchedulingClass = "idle";
      };
    };

    cleanup-pkg-caches = {
      description = "Prune pnpm, npm, Go, uv, Bun, Yarn, Nix, stale .next, and Trash caches";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${cleanupPkgCachesScript}";
        Nice = 19;
        IOSchedulingClass = "idle";
      };
    };

    audit-large-dev-dirs = {
      description = "Audit stale large (>5 GiB, >14d) .claude-dev directories";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${auditLargeDevDirsScript}";
        Nice = 19;
        IOSchedulingClass = "idle";
      };
    };

    prune-nix-gcroots = {
      description = "Prune stale /tmp, result*, and >90d .direnv Nix auto GC roots";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pruneNixGcrootsScript}";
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
    archive-board-journal = lib.mkIf isHelios {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "hourly";
        Persistent = true;
      };
    };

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

    audit-large-dev-dirs = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "weekly";
        Persistent = true;
        RandomizedDelaySec = "1h";
      };
    };

    prune-nix-gcroots = {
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
