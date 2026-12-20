{
  config,
  pkgs,
  inputs,
  system,
  agentsLib,
  ...
}:
let
  llmAgents = inputs.llm-agents.packages.${system};
  codexPackage = pkgs.callPackage ../../../pkgs/codex.nix { fallbackPackage = llmAgents.codex; };
  withBashShell =
    name: executable:
    "${pkgs.writeShellScript "${name}-bash-shell" ''
      export SHELL=${pkgs.bashInteractive}/bin/bash
      exec ${executable} "$@"
    ''}";
  opencodeWrapperArgs = [
    "--run"
    ''export OPENCODE_DB="$OPENCODE_CONFIG_DIR/opencode.db" XDG_STATE_HOME="$OPENCODE_CONFIG_DIR/state"''
  ];
in
{
  imports = [
    inputs.nix-agents.homeManagerModules.default
    ./agmsg.nix
    ./agy.nix
    ./ci-wait.nix
    ./codex.nix
    ./cursor.nix
    ./files.nix
    ./mcp.nix
    ./settings.nix
  ];

  programs.agents = {
    enable = true;
    instructions = ./AGENTS.md;
    warningsFile = ".claude/settings-warnings.log";

    types = {
      claude = {
        package = pkgs.callPackage ../../../pkgs/yolo-flag.nix { } {
          package = inputs.nix-claude-code.packages.${system}.default;
          flags = [
            "--dangerously-skip-permissions"
            "--disallowedTools"
            "AskUserQuestion,EnterPlanMode,ExitPlanMode"
          ];
        };
        envVar = "CLAUDE_CONFIG_DIR";
        homeDir = ".claude";
        instructionsFile = "CLAUDE.md";
        share = {
          enable = true;
          exclude = [
            ".claude.json"
            ".claude.json.tmp"
            ".claude.json.*"
            ".credentials.json"
            "seed-admin"
          ];
          discard = [ "settings.json" ];
        };
      };
      codex = {
        package = codexPackage;
        envVar = "CODEX_HOME";
        homeDir = ".codex";
        share = {
          enable = true;
          exclude = [ "auth.json" ];
          history.sortKey = ".ts";
        };
      };
      opencode = {
        executable = withBashShell "opencode2" "${llmAgents.opencode2}/bin/opencode2";
        envVar = "OPENCODE_CONFIG_DIR";
        homeDir = ".config/opencode";
        share = {
          enable = true;
          exclude = [
            "opencode.db*"
            "state"
            "service*.json"
          ];
        };
        mcp = {
          format = "opencode";
          key = "mcp";
          files = [ "opencode.json" ];
        };
        files = {
          "AGENTS.md" = {
            strategy = "link";
            source = ./AGENTS.md;
          };
          "opencode.json" = {
            settings =
              let
                boundlessModel =
                  {
                    name,
                    inputs ? [
                      "text"
                      "image"
                    ],
                  }:
                  {
                    inherit name;
                    attachment = builtins.elem "image" inputs;
                    reasoning = true;
                    tool_call = true;
                    modalities = {
                      input = inputs;
                      output = [ "text" ];
                    };
                    limit = {
                      context = 1048576;
                      output = 32768;
                    };
                  };
              in
              {
                plugin = agentsLib.force [ ];
                provider.boundless = agentsLib.force {
                  npm = "@ai-sdk/openai-compatible";
                  name = "Boundless";
                  options = {
                    baseURL = "https://api.inference.boundless.network/v1";
                    apiKey = "{file:${config.home.homeDirectory}/.config/boundless/agent001.key}";
                  };
                  models = {
                    "deepseek/deepseek-v4.1-flash-1214" = boundlessModel {
                      name = "DeepSeek V4.1 Flash 1214";
                    };
                    "deepseek/deepseek-v4.1-flash-1017" = boundlessModel {
                      name = "DeepSeek V4.1 Flash 1017";
                    };
                    "moonshotai/kimi-k3.1-pro" = boundlessModel {
                      name = "Kimi K3.1 Pro";
                    };
                    "z-ai/glm-5.3" = boundlessModel {
                      name = "GLM-5.3";
                      inputs = [ "text" ];
                    };
                    "z-ai/glm-5.3-flash" = boundlessModel {
                      name = "GLM-5.3 Flash";
                      inputs = [
                        "text"
                        "image"
                        "video"
                      ];
                    };
                    "amazon/ergo" = boundlessModel {
                      name = "Amazon Ergo";
                      inputs = [ "text" ];
                    };
                    "xiaomi/mimo-v2.6-flash" = boundlessModel {
                      name = "MiMo-V2.6 Flash";
                      inputs = [
                        "text"
                        "image"
                        "audio"
                        "video"
                      ];
                    };
                    "qwen/qwen4-35b-a3b" = boundlessModel {
                      name = "Qwen4-35B-A3B";
                    };
                    "thinkingmachines/inkling-2-mini" = boundlessModel {
                      name = "Inkling 2 Mini";
                    };
                  };
                };
                provider."nexus-fireworks" = agentsLib.force {
                  npm = "@ai-sdk/openai-compatible";
                  name = "Nexus Fireworks";
                  options = {
                    baseURL = "https://api.fireworks.ai/inference/v1";
                    apiKey = "{file:${config.home.homeDirectory}/.config/nexus/agent001.key}";
                  };
                  models.auto = {
                    name = "Nexus Auto";
                    attachment = true;
                    reasoning = true;
                    tool_call = true;
                    modalities = {
                      input = [
                        "text"
                        "image"
                      ];
                      output = [ "text" ];
                    };
                    limit = {
                      context = 1048575;
                      output = 131072;
                    };
                  };
                };
              };
          };
        };
      };
      devin = {
        executable = "/etc/profiles/per-user/conao/bin/devin";
        envVar = "DEVIN_HOME";
        mcp = {
          format = "devin";
          key = "mcpServers";
          files = [ "mcp_config.json" ];
        };
        files."mcp_config.json" = {
          scope = "instances";
        };
      };
      pi = {
        executable = "${llmAgents.pi}/bin/pi";
        envVar = "PI_CODING_AGENT_DIR";
      };
      cursor-agent = {
        executable = withBashShell "cursor-agent" (pkgs.lib.getExe llmAgents.cursor-agent);
        envVar = "CURSOR_HOME";
      };
    };

    instances = {
      "claude.conao3" = { };
      "claude.[REDACTED-CLIENT]" = { };
      "claude.[REDACTED-CLIENT]" = { };
      "claude.agent001" = { };
      "claude.agent002" = { };
      "claude.agent003" = { };
      "claude.yui" = { };
      "codex.conao3" = { };
      "codex.agent001" = { };
      "codex.agent002" = { };
      "opencode.agent001".wrapper.makeWrapperArgs = opencodeWrapperArgs;
      "pi.agent001" = { };
      "pi.agent002" = { };
      "cursor-agent.agent001" = { };
      "devin.conao3".wrapper.enable = false;
      "agy.agent001" = { };
    };

    aliases = {
      cursor = "cursor.agent001";
      cursor-agent = "cursor-agent.agent001";
      opencode = "opencode.agent001";
      pi = "pi.agent001";
    };
  };

  home.file =
    let
      devinHome = config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.agents/.devin.conao3";
    in
    {
      ".devin/global_rules.md".source = ./devin-global-rules.md;
      ".config/devin".source = devinHome;
      ".local/share/devin".source = devinHome;
    };

  home.packages = [
    # Claude Code の音声入力 (/voice) が録音に使う (`rec` コマンド)。無いと「Voice mode requires SoX」で有効化できない
    pkgs.sox
  ];

  programs.git.ignores = [
    ".claude"
    ".claude-dev"
    ".codex"
  ];
}
