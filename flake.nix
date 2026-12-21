{
  description = "conao3's NixOS configuration";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    # babashka comes from the stable channel: its native-image build fails against the glibc static libraries of nixos-unstable.
    nixpkgs-stable.url = "github:nixos/nixpkgs/nixos-26.11";
    flake-parts.url = "github:hercules-ci/flake-parts"; # has no nixpkgs dependency
    home-manager = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-darwin = {
      url = "github:LnL7/nix-darwin";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    emacs-overlay = {
      url = "github:nix-community/emacs-overlay";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    llm-agents = {
      url = "github:numtide/llm-agents.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-claude-code = {
      url = "github:ryoppippi/nix-claude-code";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    claude-desktop = {
      url = "github:k3d3/claude-desktop-linux-flake";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    codex-desktop-linux = {
      url = "github:ilysenko/codex-desktop-linux";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    treefmt-nix = {
      url = "github:numtide/treefmt-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    gitm = {
      url = "github:conao3/bash-gitm";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    pype = {
      url = "github:conao3/python-pype";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    [REDACTED-SECRET-TOOL]-nix = {
      url = "github:Mic92/[REDACTED-SECRET-TOOL]-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    rust-fetch-usage-limit = {
      url = "github:conao3/rust-fetch-usage-limit";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    rust-llm-quota = {
      url = "github:conao3/rust-llm-quota";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    devo = {
      url = "github:conao3/rust-devo";
      flake = false;
    };
    [REDACTED-REPO] = {
      url = "git+ssh://git@github.com/conao3/rust-[REDACTED-REPO].git";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    [REDACTED-REPO] = {
      url = "git+ssh://git@github.com/conao3/[REDACTED-REPO].git";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    chrome-devtools = {
      url = "github:conao3/rust-chrome-devtools";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    cljember = {
      url = "github:conao3/rust-cljember";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    cljgen = {
      url = "github:conao3/clojure-cljgen";
      flake = false;
    };
    document-packet = {
      url = "github:conao3/rust-document-packet";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    gh-lookout = {
      url = "github:conao3/gh-lookout";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    overhear = {
      url = "github:conao3/rust-overhear";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    sellaite = {
      url = "github:conao3/rust-sellaite";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    awsr = {
      url = "github:conao3/rust-awscli";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    bb-events = {
      url = "github:conao3/ts-bb-events";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    cwire = {
      url = "git+ssh://git@github.com/conao3/[REDACTED-REPO].git";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    [REDACTED-APP] = {
      url = "git+ssh://git@github.com/[REDACTED-ORG]/[REDACTED-APP].git";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    [REDACTED-APP] = {
      url = "git+ssh://git@github.com/[REDACTED-ORG]/[REDACTED-APP].git";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    [REDACTED-APP] = {
      url = "git+ssh://git@github.com/[REDACTED-ORG]/[REDACTED-APP].git";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    outbound-manifest = {
      url = "github:conao3/rust-outbound-manifest";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    x-search = {
      url = "github:conao3/rust-x-search";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    [REDACTED-REPO] = {
      url = "git+file:../[REDACTED-REPO]";
      flake = false;
    };
    nix-index-database = {
      url = "github:nix-community/nix-index-database";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-msb = {
      url = "github:conao3/nix-msb";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    agmsg = {
      url = "github:fujibee/agmsg/v1.9.5";
      flake = false;
    };
    cosense-cli = {
      url = "github:helpfeel/cosense-cli/v1.23.1";
      flake = false;
    };
    keg = {
      url = "github:conao3/keg.el";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
    nix-agents = {
      url = "github:conao3/nix-agents";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
      inputs.home-manager.follows = "home-manager";
    };
  };

  outputs =
    inputs:
    let
      mismatchedNixpkgs = builtins.filter (
        name:
        name != "self"
        && inputs.${name} ? inputs.nixpkgs
        && inputs.${name}.inputs.nixpkgs.outPath != inputs.nixpkgs.outPath
      ) (builtins.attrNames inputs);
    in
    assert inputs.nixpkgs.lib.assertMsg (
      mismatchedNixpkgs == [ ]
    ) "Flake inputs must share the system nixpkgs: ${builtins.concatStringsSep ", " mismatchedNixpkgs}";
    inputs.flake-parts.lib.mkFlake { inherit inputs; } {
      systems = [
        "x86_64-linux"
        "aarch64-darwin"
      ];

      imports = [
        ./flake/treefmt.nix
      ];

      perSystem =
        { pkgs, ... }:
        {
          devShells.default = pkgs.mkShell {
            packages = with pkgs; [
              gnumake
              [REDACTED-SECRET-TOOL]
              age
            ];
          };
        };

      flake =
        let
          linuxSystem = "x86_64-linux";
          macSystem = "aarch64-darwin";

          profiles = import ./home-profile;
          overlaySets = import ./overlays;

          commonNixpkgsConfig = {
            overlays = [
              inputs.emacs-overlay.overlays.default
              inputs.nix-msb.overlays.default
              (final: prev: {
                inherit (inputs.nixpkgs-stable.legacyPackages.${prev.stdenv.hostPlatform.system}) babashka;
              })
            ]
            ++ overlaySets.common
            ++ overlaySets.linux;
            config.permittedInsecurePackages = [
              "googleearth-pro-7.3.7.1327"
              "electron-39.8.10"
              "electron-40.10.5"
              "pnpm-10.29.2"
            ];
          };

          mkNixosSystem =
            hostname:
            inputs.nixpkgs.lib.nixosSystem {
              system = linuxSystem;
              specialArgs = {
                inherit inputs;
                homeProfile = profiles.${hostname};
              };
              modules = [
                ./nixos/configuration.nix
                ./nixos/home-manager.nix
                ./hosts/${hostname}
                { nixpkgs = commonNixpkgsConfig; }
                inputs.[REDACTED-SECRET-TOOL]-nix.nixosModules.[REDACTED-SECRET-TOOL]
                inputs.nix-index-database.nixosModules.nix-index
                (import (inputs.[REDACTED-REPO] + "/[REDACTED-REPO]-registry.nix"))
              ];
            };
        in
        {
          nixosConfigurations = {
            "conao-nixos-helios" = mkNixosSystem "helios";
            "conao-nixos-eos" = mkNixosSystem "eos";
            "conao-nixos-agent" = inputs.nixpkgs.lib.nixosSystem {
              system = linuxSystem;
              specialArgs = { inherit inputs; };
              modules = [ ./hosts/agent-vm ];
            };
            "conao-nixos-minimal" = inputs.nixpkgs.lib.nixosSystem {
              system = linuxSystem;
              modules = [ ./hosts/minimal ];
            };
          };

          darwinConfigurations = {
            "[REDACTED-HOST]" = inputs.nix-darwin.lib.darwinSystem {
              system = macSystem;
              specialArgs = {
                inherit inputs;
                username = profiles.macos.user;
                homeProfile = profiles.macos;
              };
              modules = [
                ./darwin/configuration.nix
                ./darwin/home-manager.nix
                ./darwin/portless.nix
                ./darwin/[REDACTED-SECRET-TOOL].nix
                { nixpkgs.overlays = overlaySets.common ++ overlaySets.darwin; }
                inputs.[REDACTED-SECRET-TOOL]-nix.darwinModules.[REDACTED-SECRET-TOOL]
              ];
            };
          };
        };
    };
}
