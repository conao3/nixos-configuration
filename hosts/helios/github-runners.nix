{
  config,
  pkgs,
  ...
}:
let
  runnerNames = [
    "sancode-org-helios-1"
    "sancode-org-helios-2"
    "sancode-org-helios-3"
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
      RUNNER_CACHE_DIR = "/var/cache/github-runner/${name}";
      SCCACHE_DIR = "/var/cache/github-runner/${name}/sccache";
      SCCACHE_CACHE_SIZE = "10G";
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
      sccache
      unzip
      util-linux
      which
      xz
      zip
      zstd
    ];
    serviceOverrides = {
      PrivateTmp = true;
      ReadWritePaths = [ "/var/cache/github-runner/${name}" ];
      Nice = 10;
      MemoryHigh = "12G";
      MemoryMax = "16G";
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
    "d /var/cache/github-runner 0750 github-runner github-runner -"
  ]
  ++ map (
    name: "d /var/lib/github-runner/work/${name} 0750 github-runner github-runner -"
  ) runnerNames
  ++ map (name: "d /var/cache/github-runner/${name} 0750 github-runner github-runner -") runnerNames;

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
