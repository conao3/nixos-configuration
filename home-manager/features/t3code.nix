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
  t3codePackages = import ../../pkgs/t3code.nix { inherit inputs pkgs system; };
  cfg = config.conao3.t3code;
  json = pkgs.formats.json { };

  threadTitleInstructions = "Write the title in English, and end it with category tags separated by single spaces (e.g. \"Find a home in Toronto #housing #canada\"). Each tag is # followed by one lowercase English word naming the area of the work (e.g. #job #accounting #housing #english #routine #t3code #nixos). Add as many tags as apply. Keep the tags of the previous title when they still fit the current work.";

  hostName = osConfig.networking.hostName or null;
  sessionPromptArgs = lib.optionals (cfg.sessionPromptFile != null) (
    [ "--append-system-prompt-file ${cfg.sessionPromptFile}" ]
    ++
      lib.optional (hostName != null)
        "--append-system-prompt \"このセッションが動いているホストは ${lib.removePrefix "conao-nixos-" hostName} (${hostName})。\""
  );
  claudeLaunchArgs = lib.concatStringsSep " " (
    sessionPromptArgs ++ [ "--disallowedTools AskUserQuestion,EnterPlanMode,ExitPlanMode" ]
  );

  claudeInstances = lib.genAttrs' cfg.claudeAccounts (
    account:
    lib.nameValuePair "claude_${account}" {
      driver = "claudeAgent";
      displayName = "Claude ${account}";
      environment = cfg.boardEnvironment;
      config = {
        homePath = "${config.home.homeDirectory}/.agents/.claude.${account}";
        launchArgs = claudeLaunchArgs;
      };
    }
  );
  codexInstances = lib.genAttrs' cfg.codexAccounts (
    account:
    lib.nameValuePair "codex_${account}" {
      driver = "codex";
      displayName = "Codex ${account}";
      environment = cfg.boardEnvironment;
      config = {
        homePath = "${config.home.homeDirectory}/.agents/.codex.${account}";
      };
    }
  );

  # Initial content of ~/.t3/userdata/settings.json, used only when the
  # file does not exist yet. After that the file is T3 Code's own: the
  # merge below applies only the ops and keeps every other key as the file
  # holds it.
  t3SettingsSeed = {
    defaultModelSelection = {
      instanceId = "claude_${builtins.head cfg.claudeAccounts}";
      model = "claude-opus-5-6";
    };
    projectSettingsFolded = true;
    compactIdleThreads = true;
    idleCompaction = "beforeCacheExpires";
    snoozeLimitedThreads = true;
    autoResumeLimitedThreads = true;
    providerInstances = claudeInstances // codexInstances // cfg.providerInstances;
  }
  // cfg.settingsSeed;

  t3SettingsSeedFile = pkgs.writeText "t3-settings-seed.json" (builtins.toJSON t3SettingsSeed);

  # programs.agents force ops (nix-agents merge.jq format): replace the
  # provider instances that this configuration declares, the Claude launch
  # arguments and the Claude / Codex environment, keep every other key.
  force = path: value: {
    op = "force";
    inherit path value;
  };
  delete = path: {
    op = "delete";
    inherit path;
  };
  t3SettingsOps = pkgs.writeText "t3-settings-ops.json" (
    builtins.toJSON (
      lib.mapAttrsToList (
        name:
        force [
          "providerInstances"
          name
        ]
      ) cfg.providerInstances
      ++ lib.concatMap (name: [
        (delete [
          "providerInstances"
          name
        ])
        (delete [
          "providerModelPreferences"
          name
        ])
      ]) cfg.retiredProviderInstances
      ++ map (
        name:
        force [
          "providerInstances"
          name
          "config"
          "launchArgs"
        ] claudeLaunchArgs
      ) (builtins.attrNames claudeInstances)
      ++ map (
        name:
        force [
          "providerInstances"
          name
          "environment"
        ] cfg.boardEnvironment
      ) (builtins.attrNames (claudeInstances // codexInstances))
      ++ [
        (force [ "threadTitleInstructions" ] threadTitleInstructions)
        (force [ "textGenerationModelSelection" ] {
          instanceId = "claude_${builtins.head cfg.claudeAccounts}";
          model = "claude-haiku-5-5";
        })
      ]
    )
  );

  # Same merge as programs.agents (nix-agents merge.jq): applies the ops
  # to the current file and writes the result back as a regular file.
  t3SettingsMerge = pkgs.writeShellScript "t3-settings-merge" ''
    set -euo pipefail
    target=$1
    ops=$2
    seed=$3
    ${pkgs.coreutils}/bin/mkdir -p "$(${pkgs.coreutils}/bin/dirname "$target")"
    if [ -f "$target" ] && [ -s "$target" ]; then
      current=$(${pkgs.coreutils}/bin/cat "$target")
    else
      current=$(${pkgs.coreutils}/bin/cat "$seed")
    fi
    out=$(printf '%s' "$current" \
      | ${lib.getExe pkgs.jq} --slurpfile ops "$ops" --arg label "t3code settings" --arg target "$target" -f ${inputs.nix-agents}/merge.jq)
    tmp=$(${pkgs.coreutils}/bin/mktemp "$(${pkgs.coreutils}/bin/dirname "$target")/.agents-merge.XXXXXX")
    warnings=$(printf '%s' "$out" | ${lib.getExe pkgs.jq} -r '.warnings[]')
    if [ -n "$warnings" ]; then
      printf '%s\n' "$warnings" >> "$(${pkgs.coreutils}/bin/dirname "$target")/settings-warnings.log"
    fi
    printf '%s' "$out" | ${lib.getExe pkgs.jq} '.result' > "$tmp"
    ${pkgs.coreutils}/bin/chmod 0644 "$tmp"
    ${pkgs.coreutils}/bin/mv -T "$tmp" "$target"
  '';
in
{
  options.conao3.t3code = {
    sessionPromptFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = "Text added to the system prompt of every Claude session.";
    };
    claudeAccounts = lib.mkOption {
      type = lib.types.nonEmptyListOf lib.types.str;
      default = [ "conao3" ];
      description = "Claude instances of programs.agents that become T3 Code providers. The first one is the default.";
    };
    codexAccounts = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "conao3" ];
      description = "Codex instances of programs.agents that become T3 Code providers.";
    };
    providerInstances = lib.mkOption {
      type = lib.types.attrsOf json.type;
      default = { };
      description = "More provider instances. Every switch writes them over the ones in settings.json.";
    };
    retiredProviderInstances = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Retired provider instance IDs removed from providerInstances and providerModelPreferences on every switch.";
    };
    settingsSeed = lib.mkOption {
      type = lib.types.attrsOf json.type;
      default = { };
      description = "Top-level keys of settings.json, used only when the file does not exist yet.";
    };
    boardEnvironment = lib.mkOption {
      type = json.type;
      readOnly = true;
      default = lib.optional (config.home.sessionVariables ? BOARD_URL) {
        name = "BOARD_URL";
        value = config.home.sessionVariables.BOARD_URL;
        sensitive = false;
      };
      description = "Provider environment entries for the task board.";
    };
  };

  config.conao3.t3code.providerInstances.acp_devin = {
    driver = "acpRegistry";
    displayName = "Devin";
    enabled = true;
    config = {
      source = "registry";
      agentId = "devin";
      commandPath = "/etc/profiles/per-user/conao/bin/devin";
    };
  };

  config.home.packages = [
    t3codePackages.t3code
    t3codePackages.t3code-desktop
  ];

  config.home.activation = {
    mergeT3Settings = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      ${t3SettingsMerge} "$HOME/.t3/userdata/settings.json" ${t3SettingsOps} ${t3SettingsSeedFile}
    '';

    # The acpRegistry provider (acp_devin) inspects the agent against this
    # cached ACP Registry index and stays unavailable until it exists.
    seedAcpRegistryIndex = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      index="$HOME/.t3/caches/acp-registry/registry.json"
      if [ ! -s "$index" ]; then
        $DRY_RUN_CMD mkdir -p "$(dirname "$index")"
        $DRY_RUN_CMD ${pkgs.curl}/bin/curl -fsS --max-time 30 -o "$index" \
          https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json \
          || echo "warning: could not fetch the ACP Registry index into $index" >&2
      fi
    '';
  };
}
