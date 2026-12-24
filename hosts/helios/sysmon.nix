{
  pkgs,
  ...
}:
let
  usage = pkgs.lib.fileset.toSource {
    root = ./usage;
    fileset = pkgs.lib.fileset.unions [
      ./usage/board_tasks.py
      ./usage/collect.py
      ./usage/meters.py
    ];
  };
in
{
  # Samples helios and eos every 10 seconds for the usage dashboard, and updates
  # the Gist of the Scriptable System Monitor widget once a minute.
  systemd.user.services.sysmon-publish = {
    description = "Monitor helios and eos for the dashboard and the widget Gist";
    wantedBy = [ "default.target" ];
    unitConfig.ConditionUser = "conao";
    path = [
      pkgs.gh
      pkgs.openssh
    ];
    serviceConfig = {
      Type = "simple";
      Restart = "always";
      RestartSec = "5s";
      ExecStart = "${pkgs.python3}/bin/python3 ${usage}/collect.py sysmon-loop %h/.local/share/llm-usage %h/.local/share/sysmon --interval 10";
    };
  };
}
