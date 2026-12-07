{ lib, pkgs, ... }:
let
  generalUrl = "https://mcp.conao3.com/servers/538486d28d054fc08c9cd23374f8e8db/mcp";
  fullUrl = "https://mcp.conao3.com/servers/360a1ac9a777476bbdd33af4835446fe/mcp";
  fullTokenFile = "$HOME/.config/contextforge/full-token";
in
{
  programs.agents.mcpServers = {
    contextforge = {
      url = generalUrl;
      bearerTokenFile = "~/.config/contextforge/general-token";
    };
  };

  # ~/agent-hub overrides the global `general` virtual server with `full`
  # for Claude Code, Codex, OpenCode, Devin, and Antigravity (agy).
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

          # Antigravity / agy workspace plugin (.agents/plugins/contextforge/)
          ${pkgs.coreutils}/bin/mkdir -p "$hub/.agents/plugins/contextforge"
          tmp=$(${pkgs.coreutils}/bin/mktemp "$hub/.agents/plugins/contextforge/plugin.json.XXXXXX")
          printf '%s\n' '{"name":"contextforge"}' > "$tmp"
          ${pkgs.coreutils}/bin/chmod 0644 "$tmp"
          ${pkgs.coreutils}/bin/mv -T "$tmp" "$hub/.agents/plugins/contextforge/plugin.json"
          tmp=$(${pkgs.coreutils}/bin/mktemp "$hub/.agents/plugins/contextforge/mcp_config.json.XXXXXX")
          ${lib.getExe pkgs.jq} -n --arg url "${fullUrl}" --arg auth "Bearer $tok" '{
            "mcpServers": {
              "full": {
                "serverUrl": $url,
                "headers": {
                  "Authorization": $auth
                }
              }
            }
          }' > "$tmp"
          ${pkgs.coreutils}/bin/chmod 0600 "$tmp"
          ${pkgs.coreutils}/bin/mv -T "$tmp" "$hub/.agents/plugins/contextforge/mcp_config.json"
        fi
  '';
}
