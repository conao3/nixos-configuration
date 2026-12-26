{
  config,
  inputs,
  lib,
  osConfig ? null,
  pkgs,
  system,
  ...
}:
let
  hostName = if osConfig != null then osConfig.networking.hostName else null;
  isNixos = pkgs.stdenv.hostPlatform.isLinux && osConfig != null;
  cfg = config.conao3.bb;
  isServer = pkgs.stdenv.hostPlatform.isLinux && cfg.serverHost != null && hostName == cfg.serverHost;

  home = config.home.homeDirectory;
  profileBin = "${config.home.profileDirectory}/bin";
  bbCli = "${inputs.llm-agents.packages.${system}.bb-app}/bin/bb";
  tailscale = "/run/current-system/sw/bin/tailscale";
  jq = lib.getExe pkgs.jq;
  bbServerPort = "38886";
  envBin = "${pkgs.coreutils}/bin/env";

  # Global machine variables: bb's built-in claude-code and codex providers
  # run on the same agent homes as T3 Code's claude_conao3 / codex_agent001.
  machineEnv = {
    CLAUDE_CONFIG_DIR = "${home}/.agents/.claude.conao3";
    CODEX_HOME = "${home}/.agents/.codex.agent001";
  }
  // lib.optionalAttrs (config.home.sessionVariables ? BOARD_URL) {
    inherit (config.home.sessionVariables) BOARD_URL;
  };

  # bb-plugins/tweaks carries the features that T3 Code gets from
  # pkgs/t3code-*.patch. Its commands take the keys the T3 Code patches use,
  # and Alt+P is freed from bb's provider cycling for them.
  tweaksPluginSource = "git:https://github.com/conao3/nixos-configuration";
  keyboardShortcuts = {
    "modelPicker.cycleProvider" = "disabled";
    "plugin:tweaks/next-user-message" = "Alt+n";
    "plugin:tweaks/previous-user-message" = "Alt+p";
    "plugin:tweaks/next-attention-thread" = "Alt+o";
  };

  devinTitleCommand = pkgs.writeShellScript "bb-devin-title" ''
    set -euo pipefail
    scratch="$("${pkgs.coreutils}/bin/mktemp" -d)"
    trap '${pkgs.findutils}/bin/find "$scratch" -depth -delete' EXIT
    export XDG_CONFIG_HOME="$scratch/config"
    export XDG_DATA_HOME="$scratch/data"
    export XDG_CACHE_HOME="$scratch/cache"
    ${pkgs.coreutils}/bin/mkdir -p "$XDG_CONFIG_HOME/devin" "$XDG_DATA_HOME/devin" "$scratch/work"
    ${pkgs.coreutils}/bin/ln -s "${home}/.agents/.devin.conao3/credentials.toml" "$XDG_DATA_HOME/devin/credentials.toml"
    ${jq} '{
      devin,
      read_config_from: {
        agents_standard: false, cursor: false, windsurf: false, claude: false, copilot: false,
        codex: false, kiro: false, opencode: false, zed: false, cloud: false
      },
      subagents_enabled: false
    }' "${home}/.agents/.devin.conao3/config.json" > "$XDG_CONFIG_HOME/devin/config.json"
    ${pkgs.coreutils}/bin/cat > "$scratch/prompt.txt"
    cd "$scratch/work"
    ${pkgs.coreutils}/bin/timeout --kill-after=3s 50s ${profileBin}/devin \
      --process-model in-process --permission-mode auto --model swe-2-1-medium \
      --respect-workspace-trust false --verbosity 0 --prompt-file "$scratch/prompt.txt" --print
  '';

  # The same title instructions as T3 Code's threadTitleInstructions. The
  # plugin pipes its prompt to this command at the end of a thread's first
  # turn and then every tenth user message. tailscaleCommand resolves which
  # tailnet host a browser opens bb from, so a new thread starts on that host.
  # pickModelCommand selects the model of a delegated child thread.
  tweaksSettings = {
    pickModelCommand = "${profileBin}/pick-model";
    tailscaleCommand = tailscale;
    titleInstructions = "Write the title in English, and end it with category tags separated by single spaces (e.g. \"Find a home in Toronto #housing #canada\"). Each tag is # followed by one lowercase English word naming the area of the work (e.g. #job #accounting #housing #english #routine #t3code #nixos). Add as many tags as apply. Keep the tags of the previous title when they still fit the current work.";
    titleCommand =
      if isNixos then
        "exec ${devinTitleCommand}"
      else
        "cd /tmp && ${envBin} CLAUDE_CONFIG_DIR=${home}/.agents/.claude.conao3 ${profileBin}/claude -p --model claude-haiku-5-5 --system-prompt 'You write titles for coding-agent conversations.' --setting-sources '' --strict-mcp-config --no-session-persistence";
  };

  customAgentsFile = pkgs.writeText "bb-custom-agents.json" (builtins.toJSON cfg.customAgents);

  # The settings live in bb's database, so they are applied through the
  # running server. A switch while bb is not running skips them; the next
  # switch with bb running applies them.
  bbConfigure = pkgs.writeShellScript "bb-configure" ''
    set -uo pipefail
    if ! ${pkgs.curl}/bin/curl -fsS --max-time 2 -o /dev/null http://127.0.0.1:${bbServerPort}/health; then
      echo "bb: server not running; skipped applying bb settings" >&2
      exit 0
    fi
    warn() { echo "warning: bb: could not apply $1" >&2; }
    ${lib.concatStrings (
      lib.mapAttrsToList (name: value: ''
        printf '%s' ${lib.escapeShellArg value} | ${bbCli} machine env set ${name} >/dev/null || warn "machine env ${name}"
      '') machineEnv
    )}
    ${bbCli} plugin config provider-acp set customAgents "$(${jq} -c . ${customAgentsFile})" >/dev/null || warn "customAgents"
    ${bbCli} settings general defaultProviderId claude-code >/dev/null || warn "defaultProviderId"
    if ! ${bbCli} plugin list 2>/dev/null | grep -q '^tweaks@'; then
      ${bbCli} plugin install ${tweaksPluginSource} --subdirectory bb-plugins/tweaks --yes >/dev/null || warn "the tweaks plugin"
    fi
    ${lib.concatStrings (
      lib.mapAttrsToList (name: value: ''
        ${bbCli} plugin config tweaks set ${name} ${lib.escapeShellArg value} >/dev/null || warn "tweaks ${name}"
      '') tweaksSettings
    )}
    ${bbCli} plugin disable inline-vis >/dev/null || warn "inline-vis"
    ${bbCli} settings experiment threadRowMetadata true >/dev/null || warn "threadRowMetadata"
    ${bbCli} thread-list prefs set showRowMetadata true >/dev/null || warn "showRowMetadata"
    ${bbCli} thread-list prefs set chronologicalSort '"created"' >/dev/null || warn "chronologicalSort"
    ${lib.concatStrings (
      lib.mapAttrsToList (command: shortcut: ''
        ${bbCli} settings keyboard set ${command} ${shortcut} >/dev/null || warn "the shortcut of ${command}"
      '') keyboardShortcuts
    )}
    ${lib.optionalString isServer ''
      ${tailscale} serve --bg --https 38443 http://127.0.0.1:${bbServerPort} >/dev/null || warn "tailscale serve"
      ${bbCli} settings general machineServerUrl ${cfg.serverUrl} >/dev/null || warn "machineServerUrl"
      ${bbCli} settings general defaultMachineAccess direct >/dev/null || warn "defaultMachineAccess"
    ''}
  '';
in
{
  options.conao3.bb = {
    sessionPromptFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = "AGENTS.md of the bb data directory.";
    };
    serverHost = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Host name of the machine whose bb serves the other machines.";
    };
    serverUrl = lib.mkOption {
      type = lib.types.str;
      default = "https://localhost:38443";
      description = "URL that the other machines reach the server at.";
    };
    serverDataDir = lib.mkOption {
      type = lib.types.str;
      default = ".bb";
      description = "Data directory of bb on the server host, relative to the home directory.";
    };
    # The machine variables (CLAUDE_CONFIG_DIR, CODEX_HOME) take precedence over a custom agent's `env`,
    # so an agent home is set through `env` in the command instead.
    customAgents = lib.mkOption {
      type = lib.types.listOf (lib.types.attrsOf lib.types.anything);
      default = [
        {
          id = "devin";
          displayName = "Devin";
          command = "${profileBin}/devin";
          args = [ "acp" ];
        }
      ];
      description = "ACP providers besides the built-in claude-code and codex.";
    };
  };

  config = lib.mkIf (pkgs.stdenv.hostPlatform.system == "x86_64-linux") {
    home.packages = [
      (pkgs.callPackage ../../pkgs/bb-desktop.nix { })
    ];

    home.file = lib.mkIf (cfg.sessionPromptFile != null) {
      ${if isServer then "${cfg.serverDataDir}/AGENTS.md" else ".bb/AGENTS.md"}.source =
        cfg.sessionPromptFile;
    };

    xdg.configFile."systemd/user/bb-host-daemon-.service.d/claude.conf".text = ''
      [Service]
      Environment=BB_CLAUDE_CODE_EXECUTABLE=${profileBin}/claude
    '';

    xdg.configFile."systemd/user/bb-host-daemon-.service.d/scheduling.conf" = lib.mkIf isServer {
      text = ''
        [Service]
        Nice=10
        CPUWeight=50
      '';
    };

    home.activation.configureBb = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      $DRY_RUN_CMD ${bbConfigure}
    '';
  };
}
