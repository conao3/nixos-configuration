{
  lib,
  buildNpmPackage,
  nodejs_24,
  src,
}:

buildNpmPackage {
  pname = "cosense-cli";
  version = "1.24.0";

  inherit src;

  nodejs = nodejs_24;

  npmDepsHash = "sha256-e34Q2uqfewjOebnQi/6dNDmEmMjhqmfG3kOhswgJojI=";

  dontNpmBuild = true;

  meta = {
    description = "Cosense (旧Scrapbox) のページを読み・調べ・編集するAgent Skill用のCLI";
    homepage = "https://github.com/helpfeel/cosense-cli";
    license = lib.licenses.mit;
    mainProgram = "cosense";
  };
}
