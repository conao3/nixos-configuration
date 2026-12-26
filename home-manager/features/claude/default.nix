{
  config,
  lib,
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
in
{
  imports = [
    inputs.nix-agents.homeManagerModules.default
    ./agmsg.nix
    ./agy.nix
    ./ci-wait.nix
    ./op-guard.nix
    ./codex.nix
    ./cursor.nix
    ./files.nix
    ./settings.nix
  ];

  programs.agents = {
    enable = true;
    instructions = lib.mkDefault ./instructions.md;
    warningsFile = ".claude/settings-warnings.log";

    types = {
      claude = {
        package = pkgs.callPackage ../../../pkgs/yolo-flag.nix { } {
          package = llmAgents.claude-code;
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
            source = config.programs.agents.instructions;
          };
          "opencode.json" = {
            settings.plugin = agentsLib.force [ ];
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
      "codex.conao3" = { };
      "devin.conao3".wrapper.enable = false;
    };
  };

  home.file =
    let
      devinHome = config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.agents/.devin.conao3";
    in
    {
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
