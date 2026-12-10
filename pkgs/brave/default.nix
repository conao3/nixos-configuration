{ callPackage }:

callPackage (import ./make-brave.nix rec {
  pname = "brave";
  version = "1.101.63";
  archives = {
    x86_64-linux = {
      url = "https://github.com/brave/brave-browser/releases/download/v${version}/brave-browser_${version}_amd64.deb";
      hash = "sha256-jbM7GhDiKXbR9f1fEN5DybnI3EWi3n/NJx4g5t5lA5Y=";
    };
  };
  optStem = "brave";
  fileStem = "brave-browser";
  appIdStem = "com.brave.Browser";
  darwinStem = "Brave Browser";
  changelogFile = "CHANGELOG_DESKTOP.md";
  homepage = "https://brave.com/";
  innerBinary = "brave";
}) { }
