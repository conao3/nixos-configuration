{
  config,
  pkgs,
  inputs,
  ...
}:
let
  cfg = config.conao3.llmUsageDashboard;
  widget = if cfg.widgetFile != null then cfg.widgetFile else pkgs.emptyFile;
  links = pkgs.writeText "links.json" (builtins.toJSON (cfg.settings.links or [ ]));
  environment.LLM_USAGE_CONFIG = "${cfg.settingsFile}";
  usage = pkgs.lib.fileset.toSource {
    root = ./.;
    fileset = pkgs.lib.fileset.unions [
      ./board_tasks.py
      ./browser-intervals.toml
      ./collect.py
      ./meters.py
      ./settings.py
      ./serve.py
      ./index.html
    ];
  };
  dashboard = "%h/.local/share/llm-usage";
  collect = "${pkgs.python3}/bin/python3 ${usage}/collect.py";
in
{
  imports = [ ./options.nix ];

  systemd.user.services.llm-usage-serve = {
    description = "Serve the AI usage dashboard at /usage/ on the tailnet";
    wantedBy = [ "default.target" ];
    unitConfig.ConditionUser = "conao";
    serviceConfig = {
      Restart = "on-failure";
      RestartSec = "30s";
      ExecStartPre = [
        "${pkgs.coreutils}/bin/install -Dm644 ${usage}/index.html ${dashboard}/index.html"
        "${pkgs.coreutils}/bin/install -Dm644 ${links} ${dashboard}/links.json"
      ];
      ExecStart = "${pkgs.python3}/bin/python3 ${usage}/serve.py --bind 127.0.0.1 --port 18765 --directory ${dashboard}";
      ExecStartPost = "${pkgs.tailscale}/bin/tailscale serve --bg --https=8765 --set-path=/usage/ http://127.0.0.1:18765";
    };
  };

  systemd.user.services.llm-usage-local = {
    description = "Collect Board tasks (10s), T3 Code threads (10s), Pick Model routes (10s), and Dots queue status (60s)";
    wantedBy = [ "default.target" ];
    unitConfig.ConditionUser = "conao";
    inherit environment;
    path = cfg.extraPath ++ [ pkgs.openssh ];
    serviceConfig = {
      Type = "simple";
      Restart = "always";
      RestartSec = "5s";
      ExecStart = "${collect} local-loop ${dashboard} --interval 10 --dots-interval 60";
    };
  };

  systemd.user.services.llm-usage-refresh = {
    inherit environment;
    description = "Collect AI quotas from Gists and provider APIs";
    unitConfig.ConditionUser = "conao";
    path = [
      pkgs.cf
      pkgs.gh
      pkgs.modal
    ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${collect} api ${widget} ${dashboard}";
    };
  };

  systemd.user.timers.llm-usage-refresh = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnStartupSec = "10s";
      OnUnitActiveSec = "3min";
      AccuracySec = "5s";
    };
  };

  systemd.user.services.llm-usage-browser = {
    inherit environment;
    description = "Collect AI quotas from signed-in browser pages";
    unitConfig.ConditionUser = "conao";
    path = [ inputs.chrome-devtools.packages.${pkgs.stdenv.hostPlatform.system}.default ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${collect} browser ${dashboard} ${usage}/meters.py ${usage}/browser-intervals.toml";
    };
  };

  systemd.user.timers.llm-usage-browser = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnStartupSec = "20s";
      OnUnitActiveSec = "15min";
      AccuracySec = "5s";
    };
  };

  systemd.user.services.llm-usage-gcp = {
    inherit environment;
    description = "Collect GCP billing";
    unitConfig.ConditionUser = "conao";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${collect} gcp ${dashboard}";
    };
  };

  systemd.user.timers.llm-usage-gcp = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnStartupSec = "30s";
      OnUnitActiveSec = "1h";
      AccuracySec = "5s";
    };
  };
}
