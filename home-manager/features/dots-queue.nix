{
  inputs,
  lib,
  osConfig ? null,
  system,
  ...
}:
let
  host = if osConfig == null then null else osConfig.networking.hostName;
  server = "conao-nixos-helios";
  cwire = inputs.cwire.packages.${system}.default;
  chrome = inputs.chrome-devtools.packages.${system}.default;
in
{
  xdg.configFile."cwire/dots-queue.json" =
    lib.mkIf
      (builtins.elem host [
        server
        "conao-nixos-eos"
      ])
      {
        text = builtins.toJSON (if host == server then { Profile = "agent001"; } else { Host = server; });
      };

  systemd.user.services.cwire-dots-queue = lib.mkIf (host == server) {
    Unit.Description = "Shared Dots subagent queue";
    Service = {
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStartPre = "${chrome}/bin/chrome-devtools profile start-profile --profile agent001";
      ExecStart = "${cwire}/bin/cwire dots worker";
      Restart = "on-failure";
      RestartSec = 15;
      UMask = "0077";
    };
    Install.WantedBy = [ "default.target" ];
  };
}
