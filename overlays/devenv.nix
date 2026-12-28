# devenv 2.4.0 pins cachix/nix 2.35, which targets libgit2 1.x while nixpkgs's
# nixComponents_git moved to libgit2 2.0.0.
final: prev: {
  devenv = prev.devenv.override {
    nixVersions = prev.nixVersions // {
      nixComponents_git = prev.nixVersions.nixComponents_git // {
        overrideSource =
          src:
          (prev.nixVersions.nixComponents_git.overrideSource src).overrideScope (
            _: prevNix: {
              nix-fetchers = prevNix.nix-fetchers.override {
                libgit2 = prev.libgit2;
              };
            }
          );
      };
    };
  };
}
