{
  pkgs,
  inputs,
  system,
  ...
}:
let
  llmAgents = inputs.llm-agents.packages.${system};
  opencodeWrapperArgs = [
    "--run"
    ''export OPENCODE_DB="$OPENCODE_CONFIG_DIR/opencode.db" XDG_STATE_HOME="$OPENCODE_CONFIG_DIR/state"''
  ];
in
{
  imports = [
    inputs.nix-agents.homeManagerModules.default
    ./agmsg.nix
    ./codex.nix
    ./cursor.nix
    ./files.nix
    ./mcp.nix
    ./settings.nix
  ];

  programs.agents = {
    enable = true;
    instructions = ./AGENTS.md;
    common = {
      ensureFiles = [ "MEMORY.md" ];
      directories = [
        "MEMORY_SUGGEST"
        "projects"
        "notes"
      ];
    };
    warningsFile = ".claude/settings-warnings.log";

    types = {
      claude = {
        package = inputs.nix-claude-code.packages.${system}.default;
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
          ];
          discard = [ "settings.json" ];
        };
      };
      codex = {
        package = llmAgents.codex;
        envVar = "CODEX_HOME";
        homeDir = ".codex";
        share = {
          enable = true;
          exclude = [ "auth.json" ];
          history.sortKey = ".ts";
        };
      };
      opencode = {
        executable = "${llmAgents.opencode2}/bin/opencode2";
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
        files."AGENTS.md" = {
          strategy = "link";
          source = ./AGENTS.md;
        };
      };
      pi = {
        executable = "${llmAgents.pi}/bin/pi";
        envVar = "PI_CODING_AGENT_DIR";
      };
      cursor-agent = {
        executable = pkgs.lib.getExe llmAgents.cursor-agent;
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
      "claude.worker" = {
        share = false;
        instructions = ./AGENTS-worker.md;
      };
      "codex.conao3" = { };
      "codex.agent001" = { };
      "codex.agent002" = { };
      "codex.worker" = {
        share = false;
        instructions = ./AGENTS-worker.md;
      };
      "opencode.agent001".wrapper.makeWrapperArgs = opencodeWrapperArgs;
      "pi.agent001" = { };
      "pi.agent002" = { };
      "cursor-agent.agent001" = { };
    };

    aliases = {
      cursor = "cursor.agent001";
      cursor-agent = "cursor-agent.agent001";
      opencode = "opencode.agent001";
      pi = "pi.agent001";
    };
  };

  home.packages = [
    # Claude Code の音声入力 (/voice) が録音に使う (`rec` コマンド)。無いと「Voice mode requires SoX」で有効化できない
    pkgs.sox
    (pkgs.writeShellApplication {
      name = "opencode-go-usage";
      runtimeInputs = [
        pkgs.sqlite
        pkgs.curl
        pkgs.jq
        pkgs.util-linux
      ];
      text = ''
        instance=''${1:-agent001}
        db="$HOME/.agents/.opencode.$instance/opencode.db"
        row=$(sqlite3 -readonly "$db" "select json_extract(value,'$.access'), json_extract(value,'$.metadata.orgID'), json_extract(value,'$.metadata.server') from credential where integration_id='opencode' and active=1")
        IFS='|' read -r token org server <<<"$row"
        if [ -z "$token" ]; then
          echo "opencode-go-usage: no active OpenCode Console credential in $db" >&2
          exit 1
        fi
        curl -fsS -H "Authorization: Bearer $token" -H "x-org-id: $org" -A opencode-go-usage/1 "$server/api/go/status" \
          | jq -r '.access.meters | to_entries[] | .value as $m
              | ($m.usedMicroCents | tonumber) as $used | ($m.limitMicroCents | tonumber) as $limit
              | "\(.key)\t\($used * 100 / $limit | floor)%\t$\($used / 1e8 * 100 | round / 100) / $\($limit / 1e8)\tresets \($m.resetsAt // "-")"' \
          | column -t -s "$(printf '\t')"
      '';
    })
  ];

  programs.git.ignores = [
    ".claude"
    ".claude-dev"
    ".codex"
  ];
}
