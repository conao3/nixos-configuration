{ config, ... }:
{
  home.file = {
    ".claude" = {
      source = ./dotclaude;
      recursive = true;
    };
    ".agents/skills/media-tools" = {
      source = ./dotclaude/skills/media-tools;
      recursive = true;
    };
    ".config/Claude/claude_desktop_config.json" = {
      text = builtins.toJSON {
        globalShortcut = "Alt+Cmd+Space";
        mcpServers = {
          claude-code = {
            command = config.programs.agents.types.claude.executable;
            args = [
              "mcp"
              "serve"
            ];
          };
        };
      };
    };
  };
}
