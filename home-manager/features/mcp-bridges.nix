{
  inputs,
  lib,
  pkgs,
  system,
  ...
}:
let
  sellaite = inputs.sellaite.packages.${system}.default;
  mcpProxy = "${pkgs.mcp-proxy}/bin/mcp-proxy";
in
{
  systemd.user.services = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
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

    shell-mcp = {
      Unit = {
        Description = "Local Linux shell MCP server (Streamable HTTP on :3735)";
        After = [ "network-online.target" ];
      };
      Service = {
        Environment = [
          "SHELL_MCP_HOST=127.0.0.1"
          "SHELL_MCP_PORT=3735"
          "SHELL_MCP_BASH=${pkgs.bashInteractive}/bin/bash"
          "SHELL_MCP_TOKEN_FILE=%h/.config/contextforge/shell-mcp-token"
          "PATH=%h/.local/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin:/run/wrappers/bin"
        ];
        ExecStart = "${pkgs.python3}/bin/python3 ${../../pkgs/shell-mcp.py}";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install.WantedBy = [ "default.target" ];
    };

    media-tools-mcp = {
      Unit = {
        Description = "media-tools MCP HTTP bridge (Streamable HTTP on :3736)";
        After = [ "network-online.target" ];
      };
      Service = {
        Environment = [
          "PATH=%h/.local/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin:/run/wrappers/bin"
        ];
        ExecStart = "${mcpProxy} --host 127.0.0.1 --port 3736 --stateless --pass-environment -- ${pkgs.python3}/bin/python3 ${../../pkgs/t3-media/t3-media.py} mcp";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install.WantedBy = [ "default.target" ];
    };
  };
}
