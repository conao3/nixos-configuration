{
  lib,
  buildNpmPackage,
  makeWrapper,
  nodejs_24,
}:

buildNpmPackage {
  pname = "vercel-board";
  version = "0.88.0";

  src = ./vercel-board;
  npmDepsHash = "sha256-Yxc4VvX1J41jA9HlkeBTmp2ryzVa5HBfjGZfcByChnA=";

  nodejs = nodejs_24;
  nativeBuildInputs = [ makeWrapper ];

  dontNpmBuild = true;

  installPhase = ''
    runHook preInstall

    mkdir -p $out/lib/vercel-board $out/bin
    cp -R node_modules package.json $out/lib/vercel-board/

    makeWrapper ${nodejs_24}/bin/node $out/bin/vb \
      --add-flags $out/lib/vercel-board/node_modules/@vercel/board/dist/cli.mjs

    runHook postInstall
  '';

  meta = {
    description = "Message board for people and agents";
    homepage = "https://github.com/vercel/board";
    license = lib.licenses.asl20;
    mainProgram = "vb";
  };
}
