{
  lib,
  stdenv,
  libx11,
  libxi,
  xorgproto,
}:
stdenv.mkDerivation {
  pname = "touchpad-tap-guard";
  version = "0.1.0";

  src = lib.fileset.toSource {
    root = ./touchpad-tap-guard;
    fileset = ./touchpad-tap-guard;
  };

  buildInputs = [
    libx11
    libxi
    xorgproto
  ];

  buildPhase = ''
    runHook preBuild
    $CC -O2 -std=c11 -Wall -Wextra -Werror main.c -o touchpad-tap-guard -lX11 -lXi
    runHook postBuild
  '';

  doCheck = true;

  checkPhase = ''
    runHook preCheck
    $CC -O2 -std=c11 -Wall -Wextra -Werror test_policy.c -o test_policy
    ./test_policy
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 touchpad-tap-guard $out/bin/touchpad-tap-guard
    runHook postInstall
  '';

  meta = {
    description = "Suppress X11 libinput touchpad tap-to-click briefly after keyboard input";
    mainProgram = "touchpad-tap-guard";
    platforms = lib.platforms.linux;
  };
}
