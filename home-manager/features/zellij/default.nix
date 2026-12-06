{ ... }:
{
  programs.zellij.enable = true;

  home.file = {
    ".config/zellij/config.kdl".source = ./config.kdl;
    ".config/zellij/layouts/[REDACTED-CLIENT].kdl".source = ./layouts/[REDACTED-CLIENT].kdl;
  };
}
