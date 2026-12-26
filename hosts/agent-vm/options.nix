{ lib, ... }:
{
  options.conao3.agentVm = {
    environmentFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "File with the API keys of the login shell and the agent services (KEY=value lines).";
    };
    ollamaUrl = lib.mkOption {
      type = lib.types.str;
      default = "http://127.0.0.1:11434";
      description = "Ollama API that the OpenClaw heartbeat uses.";
    };
    openclawExtraSetup = lib.mkOption {
      type = lib.types.lines;
      default = "";
      description = "Shell commands that edit the existing $openclaw_json after the shared settings.";
    };
  };
}
