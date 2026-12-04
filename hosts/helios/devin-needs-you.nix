{
  pkgs,
  ...
}:
{
  systemd.user.services.devin-needs-you = {
    description = "Notify T3 Code on new Devin Bot Needs you items and watched task completions";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStart = "${pkgs.python3}/bin/python3 ${./devin-needs-you.py}";
    };
  };

  systemd.user.timers.devin-needs-you = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*:0/5:40";
      AccuracySec = "5s";
      Persistent = true;
    };
  };
}
