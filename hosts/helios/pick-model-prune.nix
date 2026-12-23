{ ... }:
{
  systemd.user.services.pick-model-prune = {
    description = "Clear expired limited statuses from pick-model routes";
    unitConfig.ConditionUser = "conao";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStart = "/etc/profiles/per-user/conao/bin/pick-model prune";
    };
  };

  systemd.user.timers.pick-model-prune = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnStartupSec = "30s";
      OnUnitActiveSec = "10min";
      AccuracySec = "30s";
    };
  };
}
