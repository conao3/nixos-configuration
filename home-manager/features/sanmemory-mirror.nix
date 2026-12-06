{
  inputs,
  pkgs,
  system,
  ...
}:
let
  sanmemoryPkg = inputs.sanmemory.packages.${system}.default;
  watchScript = pkgs.writeShellScript "sanmemory-watch-mirror" ''
    set -euo pipefail
    export SANMEMORY_TOKEN="$(tr -d ' \t\r\n' < "$HOME/.config/sanmemory/full-token")"
    exec ${sanmemoryPkg}/bin/sanmemory mirror watch-mirror \
      --server "https://conao-nixos-helios.tail6dd115.ts.net:8444" \
      --dir "$HOME/memory" \
      --repo "git@github.com:conao3/memory.git" \
      --fallback-secs 60
  '';
in
{
  systemd.user.services.sanmemory-watch-mirror = {
    Unit = {
      Description = "Watch sanmemory SSE events and keep ~/memory synced for mo";
      After = [ "network-online.target" ];
    };
    Service = {
      Type = "simple";
      ExecStart = "${watchScript}";
      Restart = "always";
      RestartSec = 5;
      Environment = [
        "PATH=/etc/profiles/per-user/conao/bin:/run/current-system/sw/bin"
      ];
    };
    Install = {
      WantedBy = [ "default.target" ];
    };
  };
}
