final: prev: {
  go-tools = {
    deck = prev.buildGoModule rec {
      pname = "deck";
      version = "1.24.8";

      src = prev.fetchFromGitHub {
        owner = "k1LoW";
        repo = "deck";
        rev = "v${version}";
        sha256 = "sha256-+Can20NWswq+GvK4WDM57j8apJVwM3pZ1msNZHjSb4k=";
      };

      vendorHash = "sha256-uHEKvaGAt/WWSMT9oU1CYcNx2Z5/i75OyNNPua01qF0=";
      doCheck = false;
    };
  };
}
