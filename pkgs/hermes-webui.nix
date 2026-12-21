{
  lib,
  stdenvNoCC,
  fetchFromGitHub,
  makeWrapper,
  python3,
  hermes-agent,
}:

let
  # llm-agents' hermes-agent is a runCommand wrapper around
  # hermes-agent.unwrapped (a buildPythonApplication): the wrapper has no
  # site-packages and no propagatedBuildInputs. Build the WebUI env from the
  # unwrapped package's Python and dependencies instead, falling back to the
  # old layout when hermes-agent is a plain Python package.
  hermesAgentUnwrapped = hermes-agent.unwrapped or hermes-agent;
  agentPython = hermesAgentUnwrapped.python or python3;

  pythonEnv = agentPython.withPackages (
    ps:
    [
      ps.pyyaml
      ps.cryptography
    ]
    ++ (
      if hermes-agent ? unwrapped then
        hermesAgentUnwrapped.dependencies
      else
        [ hermes-agent ] ++ (hermes-agent.propagatedBuildInputs or [ ])
    )
  );

  # Packaged Hermes Agent (v1.0.7) ships hermes_cli.kanban_db (and its
  # kanban_db_* siblings) and hermes_cli.profiles.normalize_profile_name, so
  # the old kanban_db.py/profiles.py overlay is no longer needed. Overlaying
  # the 2026-05 copies would shadow the newer modules.
  agentSite = "${hermesAgentUnwrapped}/${agentPython.sitePackages}";
in
stdenvNoCC.mkDerivation (finalAttrs: {
  pname = "hermes-webui";
  version = "0.52.797";

  src = fetchFromGitHub {
    owner = "nesquena";
    repo = "hermes-webui";
    tag = "v${finalAttrs.version}";
    hash = "sha256-7GNrjX/92f9kfvT3Bj2fuU0g0vp0Hgdrdq5h069TIrU=";
  };

  nativeBuildInputs = [ makeWrapper ];

  installPhase = ''
    runHook preInstall

    mkdir -p "$out/share/hermes-webui"
    cp -R . "$out/share/hermes-webui"

    makeWrapper ${pythonEnv.interpreter} "$out/bin/hermes-webui" \
      --add-flags "$out/share/hermes-webui/server.py" \
      --set-default HERMES_WEBUI_AGENT_DIR "${agentSite}" \
      --set-default HERMES_WEBUI_AUTO_INSTALL "0"

    runHook postInstall
  '';

  meta = {
    description = "Lightweight web interface for Hermes Agent";
    homepage = "https://github.com/nesquena/hermes-webui";
    license = lib.licenses.mit;
    mainProgram = "hermes-webui";
    platforms = lib.platforms.unix;
  };
})
