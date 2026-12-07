{
  inputs,
  pkgs,
  system,
  ...
}:
let
  sanmemoryPkg = inputs.sanmemory.packages.${system}.default;
  syncScript = pkgs.writeShellScript "sanmemory-sync-saas-mirror" ''
    set -euo pipefail
    export SANMEMORY_TOKEN="$(tr -d ' \t\r\n' < "$HOME/.config/sanmemory/full-token")"
    exec ${sanmemoryPkg}/bin/sanmemory mirror sync-saas \
      --server "https://sanmemory.sancode.dev" \
      --dir "$HOME/memory"
  '';
in
{
  systemd.user.services.sanmemory-saas-mirror = {
    Unit = {
      Description = "Sync ~/memory read-only mirror from https://sanmemory.sancode.dev for mo";
      After = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${syncScript}";
      Environment = [
        "PATH=/etc/profiles/per-user/conao/bin:/run/current-system/sw/bin"
      ];
    };
  };

  systemd.user.timers.sanmemory-saas-mirror = {
    Unit = {
      Description = "Periodically sync ~/memory from https://sanmemory.sancode.dev";
    };
    Timer = {
      OnBootSec = "30s";
      OnUnitActiveSec = "60s";
      Persistent = true;
    };
    Install = {
      WantedBy = [ "timers.target" ];
    };
  };
}
