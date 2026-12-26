let
  # Attribute name = file name without .nix, or the directory name.
  fromDirectory =
    directory:
    builtins.listToAttrs (
      builtins.concatMap (
        name:
        let
          type = (builtins.readDir directory).${name};
          module = builtins.match "(.*)\\.nix" name;
        in
        if type == "regular" && module != null then
          [
            {
              name = builtins.head module;
              value = directory + "/${name}";
            }
          ]
        else if type == "directory" && builtins.pathExists (directory + "/${name}/default.nix") then
          [
            {
              inherit name;
              value = directory + "/${name}";
            }
          ]
        else
          [ ]
      ) (builtins.attrNames (builtins.readDir directory))
    );
  nixos = module: ../nixos + "/${module}.nix";
in
{
  nixosModules = {
    default = nixos "configuration";
    agent-vm = ../hosts/agent-vm;
    battery = ../hosts/eos/battery.nix;
    board-history = ../hosts/helios/board-history.nix;
    board-snapshot = ../hosts/helios/board-snapshot.nix;
    chrome-devtools-reaper = ../hosts/helios/chrome-devtools-reaper.nix;
    coding-agent = nixos "coding-agent";
    dashboard = nixos "dashboard";
    disk-maintenance = nixos "disk-maintenance";
    home-manager = nixos "home-manager";
    k3s = nixos "k3s";
    kill-orphan = nixos "kill-orphan";
    llm-usage-dashboard = ../hosts/helios/usage;
    llm-usage-publish = ../hosts/helios/llm-usage.nix;
    memory = nixos "memory";
    minimal = ../hosts/minimal;
    pick-model-prune = ../hosts/helios/pick-model-prune.nix;
    portless = nixos "portless";
    sunshine = ../hosts/helios/sunshine.nix;
    sysmon = ../hosts/helios/sysmon.nix;
    tmux-server = nixos "tmux-server";
    workstation = nixos "workstation";
  };

  darwinModules = {
    default = ../darwin/configuration.nix;
    home-manager = ../darwin/home-manager.nix;
    portless = ../darwin/portless.nix;
  };

  homeModules = fromDirectory ../home-manager/features // {
    base = ../home-manager/base.nix;
    pkgs = ../home-manager/pkgs.nix;
  };
}
