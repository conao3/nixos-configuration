{
  pkgs,
  lib,
  inputs,
  system,
  ...
}:
let
  agy = lib.getExe' inputs.llm-agents.packages.${system}.antigravity-cli "agy";
  t3AntigravityKey = builtins.hashString "sha256" "antigravity_agent001";
  agyMcpConfigSource = "/home/conao/.config/agy/mcp_config.json";
  agyMcpConfigTargets = [
    "$HOME/.gemini/config/mcp_config.json"
    "$HOME/.agents/.agy.agent001/config/mcp_config.json"
    "$HOME/.t3/userdata/providers/antigravity/${t3AntigravityKey}/config/mcp_config.json"
  ];
  agentModelHook = import ./agent-model/hook.nix { inherit pkgs; };
  noAskQuestionHook = pkgs.writeShellScript "agy-no-ask-question-hook" ''
    printf '%s\n' '{"decision":"deny","reason":"Do not use ask_question. Present options, recommendation, and reasoning in plain text."}'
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
  };
in
{
  programs.agents.types.agy = {
    executable = "${pkgs.writeShellScript "agy-gemini-dir" ''
      export SSH_CONNECTION="''${SSH_CONNECTION:-127.0.0.1 0 127.0.0.1 0}"
      export AGY_CLI_DISABLE_AUTO_UPDATE=1
      exec ${agy} --gemini_dir="$GEMINI_HOME" "$@"
    ''}";
    envVar = "GEMINI_HOME";
  };
  home.file = {
    ".gemini/AGENTS.md".source = ./AGENTS.md;
    ".gemini/config/hooks.json".text = hooks;
    ".agents/.agy.agent001/config/hooks.json".text = hooks;
  };
  home.activation.linkAgyMcpConfig = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -e "${agyMcpConfigSource}" ]; then
      ${lib.concatMapStringsSep "\n" (target: ''
        $DRY_RUN_CMD mkdir -p "$(dirname "${target}")"
        $DRY_RUN_CMD ln -sfn "${agyMcpConfigSource}" "${target}"
      '') agyMcpConfigTargets}
    fi
  '';
}
