{ lib, pkgs, ... }:
let
  generalUrl = "https://mcp.conao3.com/p/general/mcp";
  fullUrl = "https://mcp.conao3.com/p/full/mcp";
  fullTokenFile = "$HOME/.config/contextforge/full-token";
  contextforgeHealthCheck = pkgs.writeShellScriptBin "contextforge-health-check" ''
    exec ${pkgs.python3}/bin/python3 ${../../../pkgs/contextforge-health-check.py} "$@"
  '';
in
{
  home.packages = [ contextforgeHealthCheck ];

  programs.agents.mcpServers = {
    contextforge = {
      url = generalUrl;
      bearerTokenFile = "~/.config/contextforge/general-token";
      enableFor = [
        "claude"
        "codex"
        "cursor-agent"
        "opencode"
        "devin"
      ];
    };
    # Antigravity (agy) cannot override global MCP servers per workspace (plugins only add
    # a second prefixed server), so give it `full` globally to avoid duplicate servers.
    contextforge-full = {
      url = fullUrl;
      bearerTokenFile = "~/.config/contextforge/full-token";
      enableFor = [ "agy" ];
    };
  };

  # ~/agent-hub overrides the global `general` virtual server with `full`
  # for Claude Code, Codex, OpenCode, and Devin (agy already gets `full` globally).
  home.activation.agentHubFullMcp = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        hub="$HOME/agent-hub"
        if [ -d "$hub" ] && [ -r "${fullTokenFile}" ]; then
          tok=$(${pkgs.coreutils}/bin/tr -d ' \t\r\n' < "${fullTokenFile}")

          # Claude Code (.mcp.json; project scope ignores headersHelper so inject token with mode 0600)
          tmp=$(${pkgs.coreutils}/bin/mktemp "$hub/.mcp.json.XXXXXX")
          ${lib.getExe pkgs.jq} -n --arg url "${fullUrl}" --arg auth "Bearer $tok" '{
            "mcpServers": {
              "contextforge": {
                "type": "http",
                "url": $url,
                "headers": {
                  "Authorization": $auth
                }
              }
            }
          }' > "$tmp"
          ${pkgs.coreutils}/bin/chmod 0600 "$tmp"
          ${pkgs.coreutils}/bin/mv -T "$tmp" "$hub/.mcp.json"

          # Codex (.codex/config.toml)
          ${pkgs.coreutils}/bin/mkdir -p "$hub/.codex"
          tmp=$(${pkgs.coreutils}/bin/mktemp "$hub/.codex/config.toml.XXXXXX")
          cat > "$tmp" <<EOF
    [mcp_servers.contextforge]
    url = "${fullUrl}"

    [mcp_servers.contextforge.http_headers]
    Authorization = "Bearer $tok"
    EOF
          ${pkgs.coreutils}/bin/chmod 0600 "$tmp"
          ${pkgs.coreutils}/bin/mv -T "$tmp" "$hub/.codex/config.toml"

          # OpenCode (opencode.json)
          tmp=$(${pkgs.coreutils}/bin/mktemp "$hub/opencode.json.XXXXXX")
          ${lib.getExe pkgs.jq} -n --arg url "${fullUrl}" --arg auth "Bearer $tok" '{
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
              "contextforge": {
                "type": "remote",
                "url": $url,
                "oauth": false,
                "headers": {
                  "Authorization": $auth
                }
              }
            }
          }' > "$tmp"
          ${pkgs.coreutils}/bin/chmod 0600 "$tmp"
          ${pkgs.coreutils}/bin/mv -T "$tmp" "$hub/opencode.json"

          # Devin (.devin/mcp_config.local.json)
          ${pkgs.coreutils}/bin/mkdir -p "$hub/.devin"
          tmp=$(${pkgs.coreutils}/bin/mktemp "$hub/.devin/mcp_config.local.json.XXXXXX")
          ${lib.getExe pkgs.jq} -n --arg url "${fullUrl}" --arg auth "Bearer $tok" '{
            "mcpServers": {
              "contextforge": {
                "transport": "http",
                "url": $url,
                "headers": {
                  "Authorization": $auth
                }
              }
            }
          }' > "$tmp"
          ${pkgs.coreutils}/bin/chmod 0600 "$tmp"
          ${pkgs.coreutils}/bin/mv -T "$tmp" "$hub/.devin/mcp_config.local.json"

          # Clean up legacy Antigravity workspace plugin (agy now gets `full` globally)
          ${pkgs.coreutils}/bin/rm -rf "$hub/.agents/plugins/contextforge"
        fi
  '';
}
