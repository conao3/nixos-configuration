{ anki }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  home = config.home.homeDirectory;
  nixBuild = "/run/current-system/sw/bin/nix build --no-link --print-out-paths";
  agent = pkgs.writeShellScript "sanimmerse-agent" ''
    set -eu
    export PATH="${
      lib.makeBinPath [
        pkgs.xprop
        pkgs.xprintidle
        pkgs.playerctl
      ]
    }:$PATH"
    ${lib.optionalString anki ''
      SANIMMERSE_ANKI_PULL="$(${nixBuild} .#anki-pull)/bin/sanimmerse-anki-pull"
      export SANIMMERSE_ANKI_PULL
    ''}
    native="$(${nixBuild} .#agent-native)"
    exec ${pkgs.stdenv.cc.bintools.dynamicLinker} --library-path ${
      lib.makeLibraryPath [
        pkgs.glibc
        pkgs.stdenv.cc.cc.lib
        pkgs.zlib
      ]
    } "$native/bin/sanimmerse-linux-x64"
  '';
in
{
  systemd.user.services.sanimmerse-agent = {
    Unit = {
      Description = "sanimmerse agent (127.0.0.1:7600)";
      PartOf = [ "graphical-session.target" ];
      After = [
        "graphical-session.target"
        "network-online.target"
      ];
    };
    Service = {
      WorkingDirectory = "${home}/ghq/github.com/sancode-org/sanimmerse";
      Environment = [
        "DISPLAY=:0"
        "XAUTHORITY=${home}/.Xauthority"
        "SANIMMERSE_TOKEN_FILE=${home}/.config/sanimmerse/token"
        "SANIMMERSE_CLOUD_URL=https://sanimmerse.sancode.dev"
        "SANIMMERSE_CLOUD_TOKEN_FILE=${home}/.config/sanimmerse/cloud-token"
        "SANIMMERSE_EXTENSION_IDS=fekmbighgjoleinfeibiebhpmmnpbgfi"
      ]
      ++ lib.optionals anki [
        "SANIMMERSE_ANKIWEB_USER=conao3@gmail.com"
        "SANIMMERSE_ANKIWEB_PASSWORD_FILE=${home}/.config/anki-sync/ankiweb.pass"
      ];
      ExecStart = agent;
      Restart = "always";
      RestartSec = 30;
      TimeoutStartSec = 900;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };
}
