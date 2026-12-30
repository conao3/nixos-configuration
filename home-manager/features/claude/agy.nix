{
  config,
  pkgs,
  lib,
  inputs,
  system,
  ...
}:
let
  agy = lib.getExe' inputs.llm-agents.packages.${system}.antigravity-cli "agy";
  t3AntigravityKey = builtins.hashString "sha256" "antigravity_agent001";
  agentModelHook = import ./agent-model/hook.nix { inherit pkgs; };
  opGuardHook = import ./op-guard/hook.nix { inherit pkgs; };
  prBodyLintHook = import ./pr-body-lint/hook.nix { inherit pkgs; };
  noAskQuestionHook = pkgs.writeShellScript "agy-no-ask-question-hook" ''
    printf '%s\n' '{"decision":"deny","reason":"Do not use ask_question. Present options, recommendation, and reasoning in plain text."}'
  '';
  noSwarmHook = pkgs.writeShellScript "agy-no-swarm-hook" ''
    printf '%s\n' '{"decision":"deny","reason":"Do not use swarm. Use delegate_task or invoke_subagent when delegation is needed."}'
  '';
  hooks = builtins.toJSON {
    agent-model.PreToolUse = [
      {
        matcher = "^(invoke_subagent|call_mcp_tool|run_command)$";
        hooks = [
          {
            type = "command";
            command = "${agentModelHook} agy";
            timeout = 10;
          }
        ];
      }
    ];
    no-ask-question.PreToolUse = [
      {
        matcher = "^ask_question$";
        hooks = [
          {
            type = "command";
            command = "${noAskQuestionHook}";
            timeout = 10;
          }
        ];
      }
    ];
    no-swarm.PreToolUse = [
      {
        matcher = "^swarm$";
        hooks = [
          {
            type = "command";
            command = "${noSwarmHook}";
            timeout = 10;
          }
        ];
      }
    ];
    op-guard.PreToolUse = [
      {
        matcher = "^run_command$";
        hooks = [
          {
            type = "command";
            command = "${opGuardHook} agy";
            timeout = 10;
          }
        ];
      }
    ];
    pr-body-lint.PreToolUse = [
      {
        matcher = "^(write_file|edit_file)$";
        hooks = [
          {
            type = "command";
            command = "${prBodyLintHook} agy";
            timeout = 10;
          }
        ];
      }
    ];
  };
in
{
  programs.agents.types.agy = {
    executable = "${pkgs.writeShellScript "agy-gemini-dir" ''
      export SSH_CONNECTION="''${SSH_CONNECTION:-127.0.0.1 0 127.0.0.1 0}"
      export AGY_CLI_DISABLE_AUTO_UPDATE=1
      export AGY_CLI_AUTO_COMPACT_OVERRIDE="''${AGY_CLI_AUTO_COMPACT_OVERRIDE:-200K}"
      exec ${agy} --gemini_dir="$GEMINI_HOME" "$@"
    ''}";
    envVar = "GEMINI_HOME";
    mcp = {
      format = "agy";
      key = "mcpServers";
      files = [ "config/mcp_config.json" ];
    };
    files."config/mcp_config.json" = {
      scope = "instances";
      strategy = "overwrite";
      extraTargets = [
        ".gemini/config/mcp_config.json"
        ".t3/userdata/providers/antigravity/${t3AntigravityKey}/config/mcp_config.json"
      ];
    };
  };
  home.file = {
    ".gemini/AGENTS.md".source = config.programs.agents.instructions;
    ".gemini/config/hooks.json".text = hooks;
    ".agents/.agy.agent001/config/hooks.json".text = hooks;
  };
}
