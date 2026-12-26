{ pkgs, ... }:
{
  programs.git = {
    enable = true;
    # lfs.enable = true;
    signing.format = "openpgp";

    ignores = import ./ignore.nix;

    includes = [
      {
        condition = "gitdir:~/ghq/github.com/toyokumo/";
        contents.user.name = "Naoya Yamashita";
        contents.user.email = "naoya.yamashita@toyokumo.co.jp";
      }
    ];

    settings = {
      user = {
        name = "conao3";
        email = "conao3@gmail.com";
      };
      core = {
        hooksPath = "~/.config/git/hooks";
        # quotepath = false;
        # fsmonitor = true;
        # untrackedcache = true;
      };
      init = {
        defaultBranch = "master";
      };
      help = {
        autoCorrect = "immediate";
      };
      fetch = {
        prune = true;
      };
      rebase = {
        autoStash = true;
        autoSquash = true;
      };
      merge = {
        conflictstyle = "diff3";
      };
      color = {
        ui = "auto";
        status = "auto";
        diff = "auto";
        branch = "auto";
        interactive = "auto";
        grep = "auto";
      };
      rerere = {
        enabled = true;
      };
    };
  };

  home.file.".config/git/hooks/pre-commit" = {
    executable = true;
    force = true;
    text = ''
      #!/usr/bin/env bash
      set -euo pipefail
      exec ${pkgs.gitleaks}/bin/gitleaks git --staged --redact --no-banner
    '';
  };

  # Shared by every repository through core.hooksPath, so --no-auto-install keeps lefthook from rewriting this directory.
  home.file.".config/git/hooks/pre-push" = {
    executable = true;
    force = true;
    text = ''
      #!/usr/bin/env bash
      set -euo pipefail
      shopt -s nullglob
      configs=(lefthook.* .lefthook.* .config/lefthook.*)
      if [ "''${#configs[@]}" -eq 0 ]; then
        exit 0
      fi
      exec ${pkgs.lefthook}/bin/lefthook run pre-push --no-auto-install "$@"
    '';
  };
}
