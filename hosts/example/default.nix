# Evaluates every shared module without private settings. It has no real disk, so it is only built in CI and by `make lint`.
{ inputs, ... }:
let
  inherit (inputs.self) nixosModules;
in
{
  imports = [
    nixosModules.battery
    nixosModules.board-history
    nixosModules.board-snapshot
    nixosModules.chrome-devtools-reaper
    nixosModules.llm-usage-dashboard
    nixosModules.llm-usage-publish
    nixosModules.pick-model-prune
    nixosModules.sunshine
    nixosModules.sysmon
  ];

  networking.hostName = "conao-nixos-example";

  fileSystems."/" = {
    device = "/dev/disk/by-label/nixos";
    fsType = "ext4";
  };
}
