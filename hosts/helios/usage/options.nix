{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.conao3.llmUsageDashboard;
  toml = pkgs.formats.toml { };
in
{
  options.conao3.llmUsageDashboard = {
    settings = lib.mkOption {
      inherit (toml) type;
      default = { };
      description = "Accounts, ids and links of the dashboard. config.example.toml lists the keys.";
    };
    settingsFile = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = toml.generate "llm-usage.toml" cfg.settings;
      description = "File passed to the collectors as LLM_USAGE_CONFIG.";
    };
    widgetFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = "Scriptable widget that names the usage Gists.";
    };
    extraPath = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [ ];
      description = "Commands that the local collector runs, such as the client of a remote queue.";
    };
  };
}
