{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.conao3.jbproxy;

  configFile = pkgs.writeText "jbproxy-config.json" (
    builtins.toJSON {
      inherit (cfg)
        host
        port
        provider
        model
        temperature
        timeout
        ;
      upstream = {
        base_url = cfg.baseUrl;
        api_key = "";
        api_key_env = "JB_API_KEY";
        api_key_cmd = null;
        inherit (cfg) headers;
      };
      model_aliases = cfg.modelAliases;
      system_prompt_file = "prompts/prompt.md";
      retry_mode = cfg.retryMode;
      retry_count = cfg.retryCount;
      reasoning_effort = cfg.reasoningEffort;
      reasoning_field = cfg.reasoningField;
      max_tokens = cfg.maxTokens;
      refusal_judge = cfg.refusalJudge;
      max_continue = cfg.maxContinue;
    }
  );

  service = pkgs.writeShellScript "jbproxy" ''
    set -euo pipefail
    export JB_API_KEY="$(< "${cfg.keyFile}")"
    exec ${pkgs.python3}/bin/python3 -B ${inputs.deepseek-jailbreak-proxy}/jbproxy.py --config ${configFile}
  '';
in
{
  options.conao3.jbproxy = {
    host = lib.mkOption {
      type = lib.types.str;
      default = "127.0.0.1";
      description = "Address to bind jbproxy to.";
    };
    port = lib.mkOption {
      type = lib.types.port;
      default = 8791;
      description = "Port to bind jbproxy to.";
    };
    provider = lib.mkOption {
      type = lib.types.str;
      default = "generic";
      description = "Provider label reported by /v1/models.";
    };
    baseUrl = lib.mkOption {
      type = lib.types.str;
      default = "https://api.fireworks.ai/inference/v1";
      description = "OpenAI-compatible upstream API base URL.";
    };
    keyFile = lib.mkOption {
      type = lib.types.str;
      default = "$HOME/.config/jbproxy/api.key";
      description = "File with the upstream API key. The service shell expands $HOME.";
    };
    headers = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
      description = "Extra HTTP headers sent to the upstream API.";
    };
    model = lib.mkOption {
      type = lib.types.str;
      default = "accounts/fireworks/routers/deepseek-v4p1-flash-1214-ultrafast";
      description = "Upstream model ID.";
    };
    modelAliases = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Additional model IDs exposed by /v1/models.";
    };
    retryMode = lib.mkOption {
      type = lib.types.str;
      default = "accept+rewrite";
      description = "Refusal retry mode passed to jbproxy.";
    };
    retryCount = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 2;
      description = "Number of accept retries before rewrite.";
    };
    reasoningEffort = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = "low";
      description = "Reasoning effort sent to upstream, or null to omit.";
    };
    reasoningField = lib.mkOption {
      type = lib.types.str;
      default = "reasoning_effort";
      description = "JSON field name for reasoning effort.";
    };
    maxTokens = lib.mkOption {
      type = lib.types.ints.positive;
      default = 4096;
      description = "Default max_tokens when omitted by the client.";
    };
    temperature = lib.mkOption {
      type = lib.types.float;
      default = 0.3;
      description = "Default temperature when omitted by the client.";
    };
    refusalJudge = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Whether to call the LLM judge in the ambiguous refusal score zone.";
    };
    timeout = lib.mkOption {
      type = lib.types.ints.positive;
      default = 240;
      description = "Upstream request timeout in seconds.";
    };
    maxContinue = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 3;
      description = "Maximum automatic continuations on finish_reason=length.";
    };
  };

  config.systemd.user.services.jbproxy = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
    Unit = {
      Description = "DeepSeek jailbreak proxy (${cfg.host}:${toString cfg.port})";
      After = [ "network-online.target" ];
    };
    Service = {
      ExecStart = service;
      WorkingDirectory = "%h";
      Environment = [ "PYTHONUNBUFFERED=1" ];
      Restart = "on-failure";
      RestartSec = 5;
      UMask = "0077";
    };
    Install.WantedBy = [ "default.target" ];
  };
}
