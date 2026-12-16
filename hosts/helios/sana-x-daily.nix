{ ... }:
{
  # サナの X の 1 日 2 本投稿。前回の予約を回収し、朝枠 (07:45〜08:30 JST) と夜枠 (19:30〜21:00 JST) に次の下書きを予約する。判断が要るときだけ T3 Code のスレッドを起こす (sanmemory personal/playbook/sana-x-daily.md)
  systemd.user.services.sana-x-daily = {
    description = "Collect previous X post for Sana and schedule next morning or evening draft";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStart = "/etc/profiles/per-user/%u/bin/sana-x-daily";
    };
  };

  systemd.user.timers.sana-x-daily = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = [
        "*-*-* 07:40:00"
        "*-*-* 19:25:00"
      ];
      Persistent = true;
    };
  };
}
