{ lib, pkgs, ... }:
let
  inherit (pkgs.stdenv.hostPlatform) isDarwin isLinux;
  lsdAliases = {
    ls = "lsd";
    ll = "lsd -l";
    la = "lsd -A";
    lt = "lsd --tree";
    lla = "lsd -lA";
    llt = "lsd -l --tree";
  };
  worktrunkInit = shell: ''
    if [ -x "$HOME/.local/state/vug/current/bin/wt" ]; then
      eval "$("$HOME/.local/state/vug/current/bin/wt" config shell init ${shell})"
    fi
  '';
in
{
  # Keep the plugin installed by Home Manager's customized Vim.
  home.file.".vim/pack/home-manager/start/vim-sensible" = lib.mkIf isLinux {
    source = pkgs.vimPlugins.vim-sensible;
  };

  programs = {
    # https://nix-community.github.io/home-manager/options.xhtml
    alacritty.enable = isDarwin;
    awscli.enable = isDarwin;
    bat.enable = isDarwin;
    # Keep Home Manager's alias configuration with the vug binary on Linux.
    eza = {
      enable = true;
      package = lib.mkIf isLinux null;
    };
    fzf = {
      enable = true;
      historyWidget.command = "";
    };
    gh = {
      enable = true;
      extensions = [ pkgs.gh-poi ];
    };
    go.enable = true;
    gpg.enable = true;
    htop.enable = isDarwin;
    java.enable = true;
    jq.enable = isDarwin;
    lsd.enable = isDarwin;
    # The lsd module's aliases contain a store path. Use the vug command on Linux.
    bash = lib.mkIf isLinux {
      shellAliases = lsdAliases;
      initExtra = worktrunkInit "bash";
    };
    zsh = lib.mkIf isLinux {
      shellAliases = lsdAliases;
      initContent = worktrunkInit "zsh";
    };
    ripgrep.enable = isDarwin;
    tmux = {
      enable = true;
      package =
        if pkgs.stdenv.hostPlatform.isLinux then
          pkgs.callPackage ../../pkgs/tmux-with-server.nix { }
        else
          pkgs.tmux;
      prefix = "C-q";
      keyMode = "emacs";
      extraConfig = ''
        set -s copy-command '${
          if pkgs.stdenv.hostPlatform.isDarwin then "pbcopy" else "xsel -i --clipboard"
        }'
        set -g mouse on
        bind -n WheelUpPane if -F "#{mouse_any_flag}" "send-keys -M" "copy-mode -e"
        bind -n WheelDownPane select-pane \; send-keys -M
      '';
    };
    vim.enable = isDarwin;
    vscode.enable = !pkgs.stdenv.hostPlatform.isDarwin;
    zed-editor.enable = !pkgs.stdenv.hostPlatform.isDarwin;
  };
}
