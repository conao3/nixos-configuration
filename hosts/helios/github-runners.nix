{
  config,
  pkgs,
  ...
}:
let
  runnerNames = [
    "sancode-org-helios-1"
    "sancode-org-helios-2"
  ];

  mkRunner = name: {
    enable = true;
    url = "https://github.com/sancode-org";
    tokenFile = config.sops.secrets."github-runner-sancode-org-token".path;
    user = "github-runner";
    group = "github-runner";
    ephemeral = true;
    replace = true;
    workDir = "/var/lib/github-runner/work/${name}";
    extraLabels = [
      "helios"
      "nix"
    ];
    extraEnvironment = {
      # Prevent NixOS /etc/set-environment from overwriting workflow-modified PATH in subshells.
      __NIXOS_SET_ENVIRONMENT_DONE = "1";
    };
    extraPackages = with pkgs; [
      bash
      cacert
      coreutils
      curl
      diffutils
      findutils
      gawk
      gh
      git
      gnumake
      gnugrep
      gnused
      gnutar
      gzip
      jq
      nix
      nodejs
      openssh
      patch
      python3
      unzip
      util-linux
      which
      xz
      zip
      zstd
    ];
    serviceOverrides = {
      PrivateTmp = true;
      Nice = 10;
      MemoryHigh = "16G";
      MemoryMax = "24G";
    };
  };
in
{
  users.users.github-runner = {
    isSystemUser = true;
    group = "github-runner";
    home = "/var/lib/github-runner";
    createHome = true;
  };
  users.groups.github-runner = { };

  systemd.tmpfiles.rules = [
    "d /var/lib/github-runner/work 0750 github-runner github-runner -"
  ]
  ++ map (
    name: "d /var/lib/github-runner/work/${name} 0750 github-runner github-runner -"
  ) runnerNames;

  nix.settings.trusted-users = [ "github-runner" ];

  sops.secrets."github-runner-sancode-org-token" = {
    owner = "github-runner";
    group = "github-runner";
    mode = "0400";
  };

  services.github-runners = builtins.listToAttrs (
    map (name: {
      inherit name;
      value = mkRunner name;
    }) runnerNames
  );
}
