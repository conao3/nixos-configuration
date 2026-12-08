{ pkgs, username, ... }:

{
  nix = {
    gc = {
      automatic = true;
      interval = {
        Weekday = 1;
        Hour = 0;
        Minute = 0;
      };
      options = "--delete-older-than 14d";
    };
    optimise = {
      automatic = true;
      interval = {
        Weekday = 1;
        Hour = 1;
        Minute = 0;
      };
    };
    linux-builder.enable = true;
    settings = {
      connect-timeout = 5;
      download-attempts = 2;
      experimental-features = "nix-command flakes";
      fallback = true;
      max-jobs = 8;
      stalled-download-timeout = 30;
      extra-substituters = [
        "https://cache.numtide.com"
        "https://claude-code.cachix.org"
      ];
      extra-trusted-public-keys = [
        "niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g="
        "claude-code.cachix.org-1:YeXf2aNu7UTX8Vwrze0za1WEDS+4DuI2kVeWEE4fsRk="
      ];
    };
  };

  nixpkgs.config.allowUnfree = true;

  documentation.doc.enable = false;
  system.tools.darwin-uninstaller.enable = false;

  system = {
    primaryUser = username;
    stateVersion = 6;
    defaults = {
      NSGlobalDomain.AppleShowAllExtensions = true;
      finder = {
        AppleShowAllFiles = true;
        AppleShowAllExtensions = true;
      };
      dock = {
        autohide = true;
        show-recents = false;
      };
      trackpad = {
        Clicking = true;
        Dragging = true;
      };
    };
  };

  security = {
    pam.services.sudo_local = {
      touchIdAuth = true;
      reattach = true;
    };
  };

  homebrew = {
    enable = true;
    onActivation = {
      autoUpdate = true;
      upgrade = true;
      # cleanup = "uninstall";  # clojure/mkcert issue
    };
    taps = [
      "manaflow-ai/cmux"
    ];
    casks = [
      # keep-sorted start
      "1password"
      "KeyCastr"
      "altair-graphql-client"
      "aquaskk"
      "asana"
      "claude"
      "cmux"
      "codex"
      "codex-app"
      "corretto@11"
      "coteditor"
      "dbeaver-community"
      "docker-desktop"
      "figma"
      "firefox"
      "gimp"
      "google-chrome@beta"
      "google-japanese-ime"
      "karabiner-elements"
      "obsidian"
      "ollama-app"
      "session-manager-plugin"
      "slack"
      "thunderbird"
      "visual-studio-code"
      "zed"
      # keep-sorted end
    ];
  };

  services.tailscale = {
    enable = true;
    overrideLocalDns = true;
  };

  fonts.packages = with pkgs; [
    # keep-sorted start
    emacs-all-the-icons-fonts
    font-awesome
    font-awesome_5
    hackgen-font
    hackgen-nf-font
    # nerdfonts
    noto-fonts
    noto-fonts-cjk-sans
    noto-fonts-cjk-serif
    noto-fonts-color-emoji
    noto-fonts-emoji-blob-bin
    noto-fonts-lgc-plus
    noto-fonts-monochrome-emoji
    # keep-sorted end
  ];
}
