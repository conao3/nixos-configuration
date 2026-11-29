{
  pkgs,
  lib,
  inputs,
  system,
  ...
}:
let
  agy = lib.getExe' inputs.llm-agents.packages.${system}.antigravity-cli "agy";
in
{
  programs.agents.types.agy = {
    executable = "${pkgs.writeShellScript "agy-gemini-dir" ''
      export SSH_CONNECTION="''${SSH_CONNECTION:-127.0.0.1 0 127.0.0.1 0}"
      export AGY_CLI_DISABLE_AUTO_UPDATE=1
      exec ${agy} --gemini_dir="$GEMINI_HOME" "$@"
    ''}";
    envVar = "GEMINI_HOME";
  };
  home.file.".gemini/AGENTS.md".source = ./AGENTS.md;
}
