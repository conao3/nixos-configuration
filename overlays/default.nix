{
  common = [
    (import ./curl-cffi.nix)
    (import ./devenv.nix)
    (import ./git-wt.nix)
    (import ./go.nix)
    (import ./modal.nix)
  ];
  linux = [
    (import ./discord.nix)
    (import ./livecaptions.nix)
    (import ./tigervnc.nix)
  ];
  darwin = [
    (import ./crates-io-static.nix)
  ];
}
