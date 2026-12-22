{
  devin-cli,
  fetchurl,
  stdenvNoCC,
}:
let
  version = "3000.18.2";
  hashes = {
    x86_64-linux = {
      target = "x86_64-unknown-linux";
      hash = "sha256-Ys5WAHQzCu4SdqaCPBeTZg8EDpHs07KJ+/cPi8yP6KQ=";
    };
    aarch64-linux = {
      target = "aarch64-unknown-linux";
      hash = "sha256-6ILI/sVDOMu5PL4cVuPWwQfHxiDQfz+YO6fT3CmQwus=";
    };
    aarch64-darwin = {
      target = "aarch64-apple-darwin";
      hash = "sha256-OilSOJ0npVamjhl9tY7NTRxkKmYCdu48Mst/zcCWGyg=";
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
