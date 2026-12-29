{
  inputs,
  pkgs,
  system,
}:
{
  ghq-sync = pkgs.callPackage ./ghq-sync.nix { };
  portless = pkgs.callPackage ./portless.nix { };
}
// pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
  dashboard-frontend = pkgs.callPackage ./dashboard/frontend.nix { };
  touchpad-tap-guard = pkgs.callPackage ./touchpad-tap-guard.nix { };
  inherit (import ./t3code.nix { inherit inputs pkgs system; }) t3code t3code-desktop;
}
