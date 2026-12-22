{
  lib,
  fetchurl,
  python3,
  runtimeShell,
  stdenvNoCC,
}:
stdenvNoCC.mkDerivation (finalAttrs: {
  pname = "cli-proxy-api-management-center";
  version = "1.29.9";

  src = fetchurl {
    url = "https://github.com/router-for-me/Cli-Proxy-API-Management-Center/releases/download/v1.29.9/management.html";
    hash = "sha256-Y5MNr5F30HlncpItUZLbbbdcrae2QVtSmkohwPteZ1o=";
  };

  dontUnpack = true;

  installPhase = ''
    runHook preInstall

    install -d "$out/bin" "$out/share/cli-proxy-api-management-center"
    install -m 0644 "$src" "$out/share/cli-proxy-api-management-center/management.html"
    ln -s management.html "$out/share/cli-proxy-api-management-center/index.html"

    cat > "$out/bin/cli-proxy-api-management-center" <<EOF
    #!${runtimeShell}
    set -eu

    host="''${CLIPROXY_MGMT_CENTER_HOST:-127.0.0.1}"
    port="''${CLIPROXY_MGMT_CENTER_PORT:-8788}"

    exec ${python3}/bin/python3 -m http.server "\$port" \
      --bind "\$host" \
      --directory "$out/share/cli-proxy-api-management-center"
    EOF
    chmod +x "$out/bin/cli-proxy-api-management-center"

    runHook postInstall
  '';

  meta = {
    description = "Single-file Web UI for CLIProxyAPI Management API";
    homepage = "https://github.com/router-for-me/Cli-Proxy-API-Management-Center";
    license = lib.licenses.mit;
    mainProgram = "cli-proxy-api-management-center";
    platforms = lib.platforms.unix;
    sourceProvenance = [ lib.sourceTypes.binaryBytecode ];
  };
})
