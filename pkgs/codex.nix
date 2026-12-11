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
    version = "0.177.1";
    src = fetchurl {
      url = "https://github.com/openai/codex/releases/download/rust-v0.177.1/codex-package-x86_64-unknown-linux-musl.tar.gz";
      sha256 = "adddda54e486a41e38b700771d4bb0da1a1d51cc77a2b57dbd0ebfb08f06abf3";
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
      "$out/bin/codex" --version | grep -F '0.177.1'
    '';
    meta = {
      description = "Codex CLI from the official prebuilt release";
      homepage = "https://github.com/openai/codex";
      license = lib.licenses.asl20;
      mainProgram = "codex";
      platforms = [ "x86_64-linux" ];
    };
  }
