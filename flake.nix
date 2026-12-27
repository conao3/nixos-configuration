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
    deepseek-jailbreak-proxy = {
      url = "github:wellmade-play/deepseek-jailbreak-proxy";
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
      publicLib = import ./lib { inherit inputs; };
      modules = import ./modules;
      overlays = import ./overlays;
    in
    assert publicLib.assertMatchingNixpkgs inputs;
    inputs.flake-parts.lib.mkFlake { inherit inputs; } {
      systems = [
        "x86_64-linux"
        "aarch64-darwin"
      ];

      imports = [
        ./flake/treefmt.nix
      ];

      perSystem =
        { pkgs, system, ... }:
        {
          devShells.default = pkgs.mkShell {
            packages = [ pkgs.gnumake ];
          };

          packages = import ./pkgs { inherit inputs pkgs system; };
        };

      flake = {
        lib = publicLib;

        inherit (modules) nixosModules darwinModules homeModules;

        overlays = builtins.mapAttrs (_: inputs.nixpkgs.lib.composeManyExtensions) overlays;

        nixosConfigurations = {
          "conao-nixos-example" = publicLib.mkNixosSystem {
            homeProfile = {
              user = "conao";
              modules =
                publicLib.homeProfiles.full
                ++ publicLib.homeProfiles.full-gui
                ++ (with modules.homeModules; [
                  agent-board
                  battery-warning
                  deepseek-harness
                  demo-mode
                  gh-lookout
                  internal-panel-120hz
                  jbproxy
                  mcp-bridges
                  sellaite-dashboard
                  t3code-server
                ]);
            };
            modules = [ ./hosts/example ];
          };
          "conao-nixos-minimal" = inputs.nixpkgs.lib.nixosSystem {
            system = "x86_64-linux";
            modules = [ ./hosts/minimal ];
          };
        };
      };
    };
}
