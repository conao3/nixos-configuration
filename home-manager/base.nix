{
  lib,
  pkgs,
  username,
  ...
}:
{
  home = {
    inherit username;

    stateVersion = "24.05";

    sessionPath =
      lib.optional pkgs.stdenv.hostPlatform.isLinux "$HOME/.local/state/vug/current/bin"
      ++ [
        "$HOME/.local/bin"
        "$HOME/.elan/bin"
      ]
      ++ (
        if pkgs.stdenv.hostPlatform.isDarwin then
          [
            "$HOME/.anyenv/bin"
          ]
        else
          [ ]
      );

    language.base = "en_US.UTF-8";
  };

  programs.home-manager.enable = true;
}
