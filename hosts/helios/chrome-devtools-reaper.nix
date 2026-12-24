{
  pkgs,
  ...
}:
{
  systemd.user.services.chrome-devtools-reaper = {
    description = "Stop chrome-devtools profiles idle for 20 minutes";
    unitConfig.ConditionUser = "conao";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStart = "${pkgs.python3}/bin/python3 ${../../pkgs/chrome-devtools-reaper.py} --keep conao3 --keep agent001";
    };
  };

  systemd.user.timers.chrome-devtools-reaper = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnStartupSec = "5min";
      OnUnitActiveSec = "5min";
      AccuracySec = "30s";
    };
  };
}
