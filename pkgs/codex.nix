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
    version = "0.180.0";
    src = fetchurl {
      url = "https://github.com/openai/codex/releases/download/rust-v0.180.0/codex-package-x86_64-unknown-linux-musl.tar.gz";
      sha256 = "2cb8bcc392ab7d5a18e767bbd7350fbd88d499ada25d6ba7baaf33dc10b70cb2";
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
      "$out/bin/codex" --version | grep -F '0.180.0'
    '';
    meta = {
      description = "Codex CLI from the official prebuilt release";
      homepage = "https://github.com/openai/codex";
      license = lib.licenses.asl20;
      mainProgram = "codex";
      platforms = [ "x86_64-linux" ];
    };
  }
