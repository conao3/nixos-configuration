{
  enableGog ? false,
}:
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
  systemd.user.services = lib.mkIf pkgs.stdenv.hostPlatform.isLinux (
    {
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
    }
    // lib.optionalAttrs enableGog {
      gog-personal-mcp = {
        Unit = {
          Description = "gog MCP HTTP bridge for personal account (Streamable HTTP on :3735)";
          After = [ "network-online.target" ];
        };
        Service = {
          Environment = [
            "GOG_KEYRING_SERVICE_NAME=login"
          ];
          ExecStart = "${mcpProxy} --host 127.0.0.1 --port 3735 --stateless --pass-environment -- ${pkgs.gogcli}/bin/gog --account private mcp --allow-write";
          Restart = "on-failure";
          RestartSec = 5;
        };
        Install.WantedBy = [ "default.target" ];
      };

      gog-work-mcp = {
        Unit = {
          Description = "gog MCP HTTP bridge for [REDACTED] account (Streamable HTTP on :3736)";
          After = [ "network-online.target" ];
        };
        Service = {
          Environment = [
            "GOG_KEYRING_SERVICE_NAME=login"
          ];
          ExecStart = "${mcpProxy} --host 127.0.0.1 --port 3736 --stateless --pass-environment -- ${pkgs.gogcli}/bin/gog --account [REDACTED] mcp --allow-write";
          Restart = "on-failure";
          RestartSec = 5;
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
  );
}
