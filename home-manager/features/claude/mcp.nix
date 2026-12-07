{ pkgs, ... }:
{
  programs.agents.mcpServers = {
    # drawio-mcp-server を systemd user service (drawio-mcp) として常駐させ、全エージェントで
    # 1 プロセスを共有する。stdio でセッションごとに spawn すると拡張用 WebSocket ポート 3333 が
    # 衝突するため常駐にしている。ブラウザ拡張は ws://localhost:3333 で同 service に接続する
    drawio = {
      url = "http://127.0.0.1:3733/mcp";
      service = {
        description = "Draw.io MCP server (shared, http transport)";
        execStart = "${
          pkgs.callPackage ../../../pkgs/drawio-mcp-server.nix { }
        }/bin/drawio-mcp-server --transport http --http-port 3733 --host 127.0.0.1";
      };
    };
    penpot.url = "https://design.penpot.app/mcp/stream?userToken=\${PENPOT_MCP_KEY}";
    devin = {
      url = "https://mcp.devin.ai/mcp";
      bearerTokenFile = "~/.config/devin-mcp/key";
      enableFor = [ "claude" ];
    };
    freee.url = "https://mcp.freee.co.jp/mcp";
    clickup.url = "https://mcp.clickup.com/mcp";
    flovia = {
      url = "https://api.flovia.dev/mcp";
      bearerTokenFile = "~/.config/flovia/key";
      enableFor = [ "claude" ];
    };
    sanmemory = {
      url = "https://sanmemory.sancode.dev/mcp";
      bearerTokenFile = "~/.config/sanmemory/full-token";
      enableFor = [ "claude" ];
    };
    sanmemory-codex = {
      url = "https://sanmemory.sancode.dev/mcp";
      bearerTokenEnvVar = "SANMEMORY_TOKEN";
      enableFor = [ "codex" ];
    };
    sanchoris = {
      url = "https://sanchoris.sancode.dev/mcp";
      bearerTokenFile = "~/.config/sanchoris/mcp-token";
      enableFor = [ "claude" ];
    };
    sanchoris-codex = {
      url = "https://sanchoris.sancode.dev/mcp";
      bearerTokenEnvVar = "SANCHORIS_MCP_TOKEN";
      enableFor = [ "codex" ];
    };
    sanchoris-dev = {
      url = "https://dev-sanchoris.sancode.dev/mcp";
      bearerTokenFile = "~/.config/sanchoris/dev-mcp-token";
      enableFor = [ "claude" ];
    };
    sanchoris-dev-codex = {
      url = "https://dev-sanchoris.sancode.dev/mcp";
      bearerTokenEnvVar = "SANCHORIS_DEV_MCP_TOKEN";
      enableFor = [ "codex" ];
    };
  };
}
