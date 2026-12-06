{ ... }:
{
  programs.zellij.enable = true;

  home.file = {
    ".config/zellij/config.kdl".source = ../../../vug/files/.config/zellij/config.kdl;
    ".config/zellij/layouts/[REDACTED-CLIENT].kdl".source = ../../../vug/files/.config/zellij/layouts/[REDACTED-CLIENT].kdl;
  };
}
