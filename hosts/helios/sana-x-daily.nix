{ ... }:
{
  # サナの X の毎日の投稿。前回の予約を回収し、次の下書きを 18:00〜20:00 JST に予約する。判断が要るときだけ T3 Code のスレッドを起こす (sanmemory personal/playbook/sana-x-daily.md)
  systemd.user.services.sana-x-daily = {
    description = "Collect yesterday's X post for Sana and schedule today's draft";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStart = "/etc/profiles/per-user/%u/bin/sana-x-daily";
    };
  };

  systemd.user.timers.sana-x-daily = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 17:55:00";
      Persistent = true;
    };
  };
}
