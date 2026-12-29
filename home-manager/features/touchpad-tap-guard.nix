{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.conao3.touchpadTapGuard;
  touchpad-tap-guard = pkgs.callPackage ../../pkgs/touchpad-tap-guard.nix { };
in
{
  options.conao3.touchpadTapGuard = {
    timeoutMs = lib.mkOption {
      type = lib.types.ints.between 100 10000;
      default = 1200;
      description = "Milliseconds to keep touchpad tap-to-click disabled after keyboard input.";
    };
  };

  config = lib.mkIf (!pkgs.stdenv.hostPlatform.isDarwin) {
    systemd.user.services.touchpad-tap-guard = {
      Unit = {
        Description = "Suppress libinput touchpad tap-to-click briefly after keyboard input";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        ExecStart = "${touchpad-tap-guard}/bin/touchpad-tap-guard --timeout-ms ${toString cfg.timeoutMs}";
        Restart = "on-failure";
        RestartSec = 2;
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
  };
}
