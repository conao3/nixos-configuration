{
  lib,
  stdenvNoCC,
  fetchurl,
  fallbackPackage,
}:
if stdenvNoCC.hostPlatform.system != "x86_64-linux" then
  fallbackPackage
else
  stdenvNoCC.mkDerivation {
    pname = "codex-release";
    version = "0.179.0";
    src = fetchurl {
      url = "https://github.com/openai/codex/releases/download/rust-v0.179.0/codex-package-x86_64-unknown-linux-musl.tar.gz";
      sha256 = "415bdd1152999b6d54c36986fb8f0b6fcf0ed6dfd1fdeab6f3137273cf1eb3cf";
    };
    sourceRoot = ".";
    dontConfigure = true;
    dontBuild = true;
    dontStrip = true;
    installPhase = ''
      runHook preInstall
      mkdir -p "$out"
      cp -a bin codex-package.json codex-path codex-resources "$out/"
      runHook postInstall
    '';
    doInstallCheck = true;
    installCheckPhase = ''
      "$out/bin/codex" --version | grep -F '0.179.0'
    '';
    meta = {
      description = "Codex CLI from the official prebuilt release";
      homepage = "https://github.com/openai/codex";
      license = lib.licenses.asl20;
      mainProgram = "codex";
      platforms = [ "x86_64-linux" ];
    };
  }
