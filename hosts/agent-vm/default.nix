{
  pkgs,
  inputs,
  ...
}:

{
  system.stateVersion = "24.11";

  fileSystems."/" = {
    device = "/dev/disk/by-label/nixos";
    fsType = "ext4";
  };

  nix.settings = {
    experimental-features = [
      "nix-command"
      "flakes"
    ];
    require-sigs = false;
    trusted-users = [
      "root"
      "conao"
    ];
  };

  boot.loader.grub = {
    enable = true;
    device = "nodev";
  };

  users.users.conao = {
    isNormalUser = true;
    shell = pkgs.zsh;
    extraGroups = [ "wheel" ];
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFC6/Nfy2RrRM4oRtUw8U0JHq5CyDPXxpGGgBsnWku48 conao@nixos"
    ];
  };

  programs.zsh.enable = true;

  security.sudo.wheelNeedsPassword = false;

  services = {
    xserver = {
      enable = true;
      desktopManager.xfce = {
        enable = true;
        enableScreensaver = false;
      };
      displayManager.sessionCommands = ''
        ${pkgs.xorg.xset}/bin/xset -dpms
        ${pkgs.xorg.xset}/bin/xset s off
        ${pkgs.xorg.xset}/bin/xset s noblank
        (
          prev_mode=""
          while true; do
            mode=$(head -1 /sys/class/drm/card0-Virtual-1/modes 2>/dev/null)
            if [ -n "$mode" ] && [ "$mode" != "$prev_mode" ]; then
              ${pkgs.xorg.xrandr}/bin/xrandr --output Virtual-1 --mode "$mode"
              prev_mode="$mode"
            fi
            sleep 1
          done
        ) &
      '';
    };
    displayManager = {
      defaultSession = "xfce";
      autoLogin = {
        enable = true;
        user = "conao";
      };
    };
    openssh = {
      enable = true;
      settings.PasswordAuthentication = false;
    };
  };

  virtualisation.vmVariant.systemd.tmpfiles.rules = [
    "d /home/conao/.config 0755 conao users -"
    "d /home/conao/dev 0755 conao users -"
  ];

  virtualisation.vmVariant.virtualisation = {
    forwardPorts = [
      {
        from = "host";
        host.port = 2222;
        guest.port = 22;
      }
    ];
    sharedDirectories =
      let
        hostRepo = name: {
          source = "/home/conao/dev/repos/${name}";
          target = "/home/conao/dev/host-repos/${name}";
        };
      in
      {
        nixos-configuration = hostRepo "nixos-configuration";
        [REDACTED-SECRET-TOOL]-age = {
          source = "/home/conao/.config/[REDACTED-SECRET-TOOL]/age";
          target = "/home/conao/.config/[REDACTED-SECRET-TOOL]/age";
        };
      };
    qemu.options = [
      "-vga virtio"
      "-display gtk,zoom-to-fit=off"
    ];
  };
}
