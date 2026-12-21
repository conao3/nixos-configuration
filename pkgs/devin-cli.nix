{
  devin-cli,
  fetchurl,
  stdenvNoCC,
}:
let
  version = "3000.17.27";
  hashes = {
    x86_64-linux = {
      target = "x86_64-unknown-linux";
      hash = "sha256-vQFn7EYnPecL2VWWsK+u4rGMtpWHlSnsPeJwLMBxXck=";
    };
    aarch64-linux = {
      target = "aarch64-unknown-linux";
      hash = "sha256-wBWoBRB4rcfXZQj/UFEFzH55sZZdEwPMKToQasF/vX0=";
    };
    aarch64-darwin = {
      target = "aarch64-apple-darwin";
      hash = "sha256-TOHRnXcNafcPB8UqEPq/PJatvpwdr6fzO1tIqzYQ22Q=";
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
