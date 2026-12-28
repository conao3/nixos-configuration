{
  pkgs,
  lib,
  system,
  inputs,
  config,
  osConfig ? null,
  ...
}:
let
  cfg = config.conao3;
in
{
  options.conao3 = {
    agentEffective.tokenDirs = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "More directories of ~/.config whose *-token files agent-effective names in its output.";
    };
    firefox.extraCertificates = lib.mkOption {
      type = lib.types.listOf lib.types.path;
      default = [ ];
      description = "CA certificates that the Firefox policy installs.";
    };
    ghqSync.owners = lib.mkOption {
      type = lib.types.nonEmptyListOf lib.types.str;
      default = [ "conao3" ];
      description = "Owners that ghq-sync syncs without --owner and GHQ_SYNC_OWNERS.";
    };
  };

  # https://search.nixos.org/packages?channel=24.11
  config.home.packages =
    let
      agent-effective = pkgs.writeShellScriptBin "agent-effective" ''
        ${lib.optionalString (cfg.agentEffective.tokenDirs != [ ])
          ''export AGENT_EFFECTIVE_TOKEN_DIRS="''${AGENT_EFFECTIVE_TOKEN_DIRS-${lib.concatStringsSep ":" cfg.agentEffective.tokenDirs}}"''
        }
        exec ${pkgs.python3}/bin/python3 ${../pkgs/agent-effective.py} "$@"
      '';
      brave = pkgs.callPackage ../pkgs/brave { };
      cf = pkgs.symlinkJoin {
        name = "cf";
        paths = [ pkgs.cf ];
        nativeBuildInputs = [ pkgs.makeWrapper ];
        postBuild = ''
          wrapProgram $out/bin/cf --set-default CF_SEND_TELEMETRY 0
          wrapProgram $out/bin/cloudflare --set-default CF_SEND_TELEMETRY 0
        '';
      };
      cgpu = pkgs.callPackage ../pkgs/cgpu { };
      claude-desktop-with-fhs = pkgs.callPackage ../pkgs/claude-desktop-fhs.nix {
        src = inputs.claude-desktop;
      };
      chrome-devtools = inputs.chrome-devtools.packages.${system}.default;
      cli-proxy-api-management-center = pkgs.callPackage ../pkgs/cli-proxy-api-management-center.nix { };
      cljember = inputs.cljember.packages.${system}.default;
      comma = pkgs.callPackage ../pkgs/comma.nix {
        inherit (inputs.nix-index-database.packages.${system}) comma-with-db;
      };
      devin-cli = pkgs.callPackage ../pkgs/yolo-flag.nix { } {
        package = pkgs.callPackage ../pkgs/devin-cli.nix { };
        flags = [
          "--permission-mode"
          "dangerous"
          "--respect-workspace-trust"
          "false"
        ];
      };
      cosense-cli = pkgs.callPackage ../pkgs/cosense-cli.nix { src = inputs.cosense-cli; };
      document-packet = inputs.document-packet.packages.${system}.default;
      firefox =
        if cfg.firefox.extraCertificates == [ ] then
          pkgs.firefox
        else
          pkgs.firefox.override {
            extraPolicies.Certificates.Install = map (path: "${path}") cfg.firefox.extraCertificates;
          };
      ghq-sync = pkgs.callPackage ../pkgs/ghq-sync.nix { defaultOwners = cfg.ghqSync.owners; };
      latest-model = pkgs.writeShellScriptBin "latest-model" ''
        exec ${pkgs.python3}/bin/python3 "$HOME/ghq/github.com/conao3/nixos-configuration/pkgs/pick-model/latest-model.py" "$@"
      '';
      lightpanda = pkgs.callPackage ../pkgs/lightpanda.nix { };
      mo = pkgs.callPackage ../pkgs/mo.nix { };
      outbound-manifest = inputs.outbound-manifest.packages.${system}.default;
      portless = pkgs.callPackage ../pkgs/portless.nix { };
      rec-audio = pkgs.callPackage ../pkgs/rec-audio.nix {
        excludedSinkNames =
          lib.optionals (osConfig != null && osConfig.networking.hostName == "conao-nixos-eos")
            [
              "alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__HDMI1__sink"
              "alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__HDMI2__sink"
              "alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__HDMI3__sink"
            ];
      };
      rec-screen = pkgs.callPackage ../pkgs/rec-screen.nix { };
      speak = pkgs.callPackage ../pkgs/speak.nix { };
      voice-type = pkgs.callPackage ../pkgs/voice-type.nix { };
      x-search = inputs.x-search.packages.${system}.default;
      devo = pkgs.rustPlatform.buildRustPackage {
        pname = "devo";
        version = "0.1.0";
        src = inputs.devo;
        cargoLock.lockFile = inputs.devo + "/Cargo.lock";
        # The e2e tests need a tmux server and /usr/bin/env, which the build sandbox lacks.
        cargoTestFlags = [ "--bins" ];
      };
      gogcli = pkgs.symlinkJoin {
        name = "gogcli";
        paths = [ pkgs.gogcli ];
        nativeBuildInputs = [ pkgs.makeWrapper ];
        postBuild = ''
          wrapProgram $out/bin/gog --set-default GOG_KEYRING_SERVICE_NAME login
        '';
      };
      wrangler = pkgs.writeShellScriptBin "wrangler" ''
        export WRANGLER_SEND_METRICS="''${WRANGLER_SEND_METRICS:-false}"
        exec ${pkgs.nodejs_24}/bin/npx --yes wrangler@4.62.0 "$@"
      '';
      pick-model = pkgs.writeShellScriptBin "pick-model" ''
        exec ${pkgs.python3}/bin/python3 "$HOME/ghq/github.com/conao3/nixos-configuration/pkgs/pick-model/pick-model.py" "$@"
      '';
      t3-media = pkgs.writeShellScriptBin "t3-media" ''
        exec ${pkgs.python3}/bin/python3 ${../pkgs/t3-media/t3-media.py} "$@"
      '';
      t3-prompt-filter = pkgs.writeShellScriptBin "t3-prompt-filter" ''
        exec ${pkgs.python3}/bin/python3 "$HOME/ghq/github.com/conao3/nixos-configuration/pkgs/t3-prompt-filter/t3-prompt-filter.py" "$@"
      '';
      inherit
        (pkgs.callPackage ../pkgs/dev.nix {
          inherit devo;
          tmux =
            if pkgs.stdenv.hostPlatform.isLinux then
              pkgs.callPackage ../pkgs/tmux-with-server.nix { }
            else
              pkgs.tmux;
        })
        dev
        dev-stop
        ;

      # https://search.nixos.org/packages
      commonPackages = with pkgs; [
        # keep-sorted start
        agent-effective
        babashka
        bottom
        cf
        cgpu
        chrome-devtools
        cli-proxy-api-management-center
        clj-kondo
        cljember
        clojure-mcp-light
        comma
        coreutils
        cosense-cli
        dev
        dev-stop
        devenv
        devin-cli
        diffutils
        dig
        document-packet
        duckdb
        eask-cli
        ffmpeg
        file
        ghostscript
        ghq
        ghq-sync
        git-secrets
        git-wt
        gogcli
        groff
        imagemagick
        inetutils
        latest-model
        libgccjit
        mo
        modal
        neil
        ngrok
        nkf
        obsidian
        outbound-manifest
        parallel
        perl
        pick-model
        portless
        postgresql
        python3
        rar
        rlwrap
        ruby
        sqldef
        sqlite
        ssm-session-manager-plugin
        t3-media
        t3-prompt-filter
        tig
        tokei
        tree
        unixtools.watch
        unzip
        wrangler
        x-search
        zip
        zlib
        # keep-sorted end
      ];

      linuxPackages = with pkgs; [
        # keep-sorted start
        anki-bin
        binutils
        brave
        burpsuite
        chromium
        dbeaver-bin
        discord
        firefox
        gimp
        gnome-system-monitor
        google-chrome
        googleearth-pro
        gparted
        libreoffice
        lightpanda
        livecaptions
        logseq_2
        microsandbox
        moonlight-qt
        neothesia
        ollama
        pavucontrol
        pciutils
        qdirstat
        qpdfview
        rec-audio
        rec-screen
        seahorse
        slack
        speak
        steam-run
        telegram-desktop
        tigervnc
        vlc
        voice-type
        xclip
        xsel
        # keep-sorted end
      ];

      macPackages = with pkgs; [
        # keep-sorted start
        gnumake
        pngpaste
        # keep-sorted end
      ];

      shogiPackages = with pkgs; [
        # keep-sorted start
        apery
        gnushogi
        # shogihome # electron build broken: 39-angle-patchdir.patch fails to apply
        yaneuraou
        # keep-sorted end
      ];

      languageServers = with pkgs; [
        # keep-sorted start
        clojure-lsp
        emacs-lsp-booster
        nixd
        # nodePackages.graphql-language-service-cli
        # keep-sorted end
      ];

      inputPackages = [
        (inputs.llm-agents.packages.${system}.codex-acp.override {
          codex = pkgs.callPackage ../pkgs/codex.nix {
            fallbackPackage = inputs.llm-agents.packages.${system}.codex;
          };
        })
        (lib.lowPrio inputs.llm-agents.packages.${system}.bb-app)
        inputs.awsr.packages.${system}.default
        inputs.bb-events.packages.${system}.default
        inputs.gitm.packages.${system}.default
        inputs.keg.packages.${system}.default
        inputs.pype.packages.${system}.default
        inputs.rust-llm-quota.packages.${system}.default
        devo
        pkgs.nodejs_24
        pkgs.pnpm_10
      ]
      ++ (
        if pkgs.stdenv.hostPlatform.isDarwin then
          [ ]
        else
          [
            claude-desktop-with-fhs
          ]
      )
      ++ [
        # cmd/agent-deck tests time out after 10m in the nix sandbox on 1.16.48.
        (inputs.llm-agents.packages.${system}.agent-deck.overrideAttrs { doCheck = false; })
      ]
      ++ (with inputs.llm-agents.packages.${system}; [
        # keep-sorted start
        aperant
        ck
        claude-agent-acp
        copilot-language-server
        # eca
        # gastown
        grok
        happy-coder
        # TODO: https://github.com/Dicklesworthstone/mcp_agent_mail
        # TODO: https://github.com/steveyegge/efrit
        workmux
        # keep-sorted end
      ]);

    in
    commonPackages
    ++ (if pkgs.stdenv.hostPlatform.isDarwin then macPackages else linuxPackages)
    ++ languageServers
    ++ inputPackages
    ++ shogiPackages;
}
