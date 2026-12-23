{ pkgs, ... }:
let
  hook = import ./op-guard/hook.nix { inherit pkgs; };
in
{
  programs.agents.types.codex.files."rules/op.rules" = {
    strategy = "overwrite";
    source = ./op-guard/codex.rules;
  };

  programs.agents.types.opencode.files."plugins/op-guard.ts" = {
    strategy = "link";
    source = pkgs.replaceVars ./op-guard/opencode-plugin.ts { inherit hook; };
  };
}
