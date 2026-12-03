{ callPackage }:

callPackage (import ./make-brave.nix rec {
  pname = "brave";
  version = "1.100.62";
  archives = {
    x86_64-linux = {
      url = "https://github.com/brave/brave-browser/releases/download/v${version}/brave-browser_${version}_amd64.deb";
      hash = "sha256-4nkzEZy96h7/5VsDF3u4OQmkFKl3YUS9LdSi6MoTcVU=";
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
