{
  config,
  inputs,
  lib,
  pkgs,
  system,
  ...
}:
let
  sellaite = inputs.sellaite.packages.${system}.default;
  cfg = config.conao3.sellaiteDashboard;
  cleanupRetiredSellaiteChromeSocket = pkgs.writeScript "cleanup-retired-sellaite-chrome-socket" ''
    #!${pkgs.python3}/bin/python3
    import os
    import re
    from pathlib import Path

    cfg_path = Path.home() / ".config" / "chrome-devtools" / "config.toml"
    if not cfg_path.exists():
        raise SystemExit(0)

    retired = f"/run/user/{os.getuid()}/sellaite-chrome/wayland-0"
    line_re = re.compile(rf'^\s*wayland_display\s*=\s*"{re.escape(retired)}"\s*(?:#.*)?\r?\n?$')
    lines = cfg_path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if not line_re.match(line)]
    if len(kept) == len(lines):
        raise SystemExit(0)

    tmp_path = cfg_path.with_suffix(".toml.tmp")
    tmp_path.write_text("".join(kept), encoding="utf-8")
    os.replace(tmp_path, cfg_path)
  '';
in
{
  options.conao3.sellaiteDashboard = {
    publicOrigin = lib.mkOption {
      type = lib.types.str;
      default = "http://127.0.0.1:8730";
      example = "https://host.example.ts.net:8731";
      description = "Origin that the browser opens the dashboard from.";
    };
    allowedLogins = lib.mkOption {
      type = lib.types.str;
      default = "nobody@example.com";
      description = "Tailscale login that may open the dashboard.";
    };
  };

  config.home.packages = [ sellaite ];

  config.home.activation.cleanupRetiredSellaiteChromeSocket =
    lib.mkIf pkgs.stdenv.hostPlatform.isLinux
      (
        lib.hm.dag.entryAfter [ "writeBoundary" ] ''
          run ${cleanupRetiredSellaiteChromeSocket}
        ''
      );

  # sellaite (conao3/rust-sellaite) のダッシュボード。127.0.0.1:8730 で待ち、tailnet へは `tailscale serve --bg --https=8731 http://127.0.0.1:8730` を
  # 各ホストで一度実行して出す (tailscaled が設定を保持する)。`Tailscale-User-Login` が --allowed-logins に無い要求は 403 になる
  config.systemd.user.services.sellaite-dashboard = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
    Unit = {
      Description = "sellaite dashboard (Tailscale Serve :8731)";
      After = [ "network-online.target" ];
    };
    Service = {
      ExecStart = "${sellaite}/bin/sellaite dashboard start-dashboard --no-token --public-origins ${cfg.publicOrigin} --allowed-logins ${cfg.allowedLogins}";
      Restart = "on-failure";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };
}
