{ pkgs, inputs, ... }:
let
  cwire = inputs.cwire.packages.${pkgs.stdenv.hostPlatform.system}.default;
  widget = pkgs.writeText "usage-widget.js" (
    builtins.readFile "${inputs.[REDACTED-REPO]}/widgets/usage-widget.js"
  );
  usage = pkgs.lib.fileset.toSource {
    root = ./.;
    fileset = pkgs.lib.fileset.unions [
      ./collect.py
      ./meters.py
      ./serve.py
      ./index.html
    ];
  };
  dashboard = "%h/.local/share/llm-usage";
in
{
  systemd.user.services.llm-usage-serve = {
    description = "Serve the AI usage dashboard at /usage/ on the tailnet";
    wantedBy = [ "default.target" ];
    unitConfig.ConditionUser = "conao";
    serviceConfig = {
      Restart = "on-failure";
      RestartSec = "30s";
      ExecStartPre = "${pkgs.coreutils}/bin/install -Dm644 ${usage}/index.html ${dashboard}/index.html";
      ExecStart = "${pkgs.python3}/bin/python3 ${usage}/serve.py --bind 127.0.0.1 --port 18765 --directory ${dashboard}";
      ExecStartPost = "${pkgs.tailscale}/bin/tailscale serve --bg --https=8765 --set-path=/usage/ http://127.0.0.1:18765";
    };
  };

  systemd.user.services.llm-usage-refresh = {
    description = "Collect AI quotas and Dots queue status";
    unitConfig.ConditionUser = "conao";
    path = [
      pkgs.gh
      pkgs.modal
      inputs.chrome-devtools.packages.${pkgs.stdenv.hostPlatform.system}.default
      cwire
    ];
    serviceConfig = {
      Type = "oneshot";
      ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p ${dashboard}";
      ExecStart = "${pkgs.python3}/bin/python3 ${usage}/collect.py ${widget} ${dashboard}/data.json ${usage}/meters.py";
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
}
