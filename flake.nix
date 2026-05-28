{
  description = "conao3's NixOS configuration";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    flake-parts.url = "github:hercules-ci/flake-parts"; # has no nixpkgs dependency
    home-manager = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    home-manager-worktrunk = {
      url = "github:conao3/home-manager/feature/add-program-worktrunk";
      flake = false;
    };
    nix-darwin = {
      url = "github:LnL7/nix-darwin";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    emacs-overlay = {
      url = "github:nix-community/emacs-overlay";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    mac-app-util = {
      url = "github:hraban/mac-app-util";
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
    cljgen = {
      url = "github:conao3/clojure-cljgen";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-flake-clojure = {
      url = "github:conao3-playground/nix-flake-clojure";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    claude-desktop = {
      url = "github:k3d3/claude-desktop-linux-flake";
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
    arto = {
      url = "github:arto-app/Arto";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    devo = {
      url = "github:conao3/rust-devo";
      flake = false;
    };
    [REDACTED-REPO] = {
      url = "git+file:../[REDACTED-REPO]";
      flake = false;
    };
    clojure-mcp-light = {
      url = "github:bhauman/clojure-mcp-light/v0.2.2";
      flake = false;
    };
    nix-msb = {
      url = "github:conao3/nix-msb";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    keg = {
      url = "github:conao3/keg.el";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
      inputs.treefmt-nix.follows = "treefmt-nix";
    };
  };

  outputs =
    inputs:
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

          commonNixpkgsConfig = {
            overlays = [
              inputs.emacs-overlay.overlays.default
              inputs.nix-msb.overlays.default
              (import ./overlays/go.nix)
              (import ./overlays/direnv.nix)
              (import ./overlays/node-packages.nix)
              (import ./overlays/cursor.nix)
            ];
            config.permittedInsecurePackages = [
              "googleearth-pro-7.3.7.1155"
              "electron-39.8.10"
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
              modules = [
                ./hosts/agent-vm
                { nixpkgs.config.allowUnfree = true; }
                inputs.home-manager.nixosModules.home-manager
                {
                  home-manager = {
                    useGlobalPkgs = true;
                    useUserPackages = true;
                    backupFileExtension = "backup";
                    extraSpecialArgs = {
                      inherit inputs;
                      system = linuxSystem;
                    };
                    sharedModules = [ inputs.[REDACTED-SECRET-TOOL]-nix.homeManagerModules.[REDACTED-SECRET-TOOL] ];
                    users.conao = import ./hosts/agent-vm/home.nix;
                  };
                }
              ];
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
                {
                  nixpkgs.overlays = [
                    (import ./overlays/go.nix)
                    (import ./overlays/direnv.nix)
                    (import ./overlays/crates-io-static.nix)
                  ];
                }
              ];
            };
          };
        };
    };
}
