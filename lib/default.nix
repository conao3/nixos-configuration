{ inputs }:
let
  inherit (inputs.nixpkgs) lib;
  overlaySets = import ../overlays;

  nixpkgsModule = {
    nixpkgs = {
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
  };
in
{
  # home-manager module lists shared by the hosts.
  homeProfiles = {
    full = import ../home-profile/full.nix;
    full-gui = import ../home-profile/full-gui.nix;
  };

  # Returns true, or stops the evaluation when an input of `flakeInputs` does
  # not follow its `nixpkgs`. Use it as `assert assertMatchingNixpkgs inputs;`.
  assertMatchingNixpkgs =
    flakeInputs:
    let
      mismatched = builtins.filter (
        name:
        name != "self"
        && flakeInputs.${name} ? inputs.nixpkgs
        && flakeInputs.${name}.inputs.nixpkgs.outPath != flakeInputs.nixpkgs.outPath
      ) (builtins.attrNames flakeInputs);
    in
    lib.assertMsg (
      mismatched == [ ]
    ) "Flake inputs must share the system nixpkgs: ${builtins.concatStringsSep ", " mismatched}";

  # homeProfile = { user = "<login>"; modules = [ <home-manager modules> ]; }.
  # The modules receive this flake's inputs as `inputs`; pass other inputs under
  # another name through `specialArgs`, which home-manager modules receive too.
  mkNixosSystem =
    {
      homeProfile,
      modules ? [ ],
      specialArgs ? { },
      system ? "x86_64-linux",
    }:
    lib.nixosSystem {
      inherit system;
      specialArgs = {
        inherit inputs homeProfile;
      }
      // specialArgs;
      modules = [
        ../nixos/configuration.nix
        ../nixos/home-manager.nix
        { home-manager.extraSpecialArgs = specialArgs; }
      ]
      ++ modules
      ++ [
        nixpkgsModule
        inputs.nix-index-database.nixosModules.nix-index
      ];
    };

  mkDarwinSystem =
    {
      homeProfile,
      modules ? [ ],
      specialArgs ? { },
      system ? "aarch64-darwin",
    }:
    inputs.nix-darwin.lib.darwinSystem {
      inherit system;
      specialArgs = {
        inherit inputs homeProfile;
        username = homeProfile.user;
      }
      // specialArgs;
      modules = [
        ../darwin/configuration.nix
        ../darwin/home-manager.nix
        ../darwin/portless.nix
        { home-manager.extraSpecialArgs = specialArgs; }
      ]
      ++ modules
      ++ [
        { nixpkgs.overlays = overlaySets.common ++ overlaySets.darwin; }
      ];
    };
}
