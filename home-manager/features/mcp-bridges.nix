{
  inputs,
  lib,
  pkgs,
  system,
  ...
}:
let
  sellaite = inputs.sellaite.packages.${system}.default;
  drawioMcp = pkgs.callPackage ../../pkgs/drawio-mcp-server.nix { };
  mcpProxy = "${pkgs.mcp-proxy}/bin/mcp-proxy";
in
{
  systemd.user.services = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
    drawio-mcp = {
      Unit.Description = "Draw.io MCP server (shared, http transport)";
      Service = {
        ExecStart = "${drawioMcp}/bin/drawio-mcp-server --transport http --http-port 3733 --host 127.0.0.1";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install.WantedBy = [ "default.target" ];
    };

    sellaite-mcp = {
      Unit = {
        Description = "sellaite MCP HTTP bridge (Streamable HTTP on :3734)";
        After = [ "network-online.target" ];
      };
      Service = {
        ExecStart = "${mcpProxy} --host 127.0.0.1 --port 3734 --stateless --pass-environment -- ${sellaite}/bin/sellaite mcp serve-mcp";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install.WantedBy = [ "default.target" ];
    };
  };
}
