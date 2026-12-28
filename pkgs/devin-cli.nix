{
  devin-cli,
  fetchurl,
  stdenvNoCC,
}:
let
  version = "3000.18.13";
  hashes = {
    x86_64-linux = {
      target = "x86_64-unknown-linux";
      hash = "sha256-Hty0Gf07EydiTCRY19CNtlOnYZprV4MQdqf+bInzWJ0=";
    };
    aarch64-linux = {
      target = "aarch64-unknown-linux";
      hash = "sha256-sh/R0fsPAL3AWtuBzZ4O9TXpauNcqKP3reAItzkbQA8=";
    };
    aarch64-darwin = {
      target = "aarch64-apple-darwin";
      hash = "sha256-yRfj9+Bw+kFm71bK7xeX6CmOQAA8dHB5pjnJfbsmRAo=";
    };
  };
  source = hashes.${stdenvNoCC.hostPlatform.system};
in
devin-cli.overrideAttrs {
  inherit version;
  src = fetchurl {
    url = "https://static.devin.ai/cli/${version}/devin-${version}-${source.target}.tar.gz";
    inherit (source) hash;
  };
}
