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
  isNixos = pkgs.stdenv.hostPlatform.isLinux && osConfig != null;

  hostName = osConfig.networking.hostName;

  threadTitleInstructions = "Write the title in English, and end it with category tags separated by single spaces (e.g. \"Find a home in Toronto #housing #canada\"). Each tag is # followed by one lowercase English word naming the area of the work (e.g. #job #accounting #housing #english #routine #t3code #nixos). Add as many tags as apply. Keep the tags of the previous title when they still fit the current work.";

  claudeLaunchArgs = "--append-system-prompt-file ${./claude/t3-code-session.md} --append-system-prompt \"このセッションが動いているホストは ${lib.removePrefix "conao-nixos-" hostName} (${hostName})。\" --disallowedTools AskUserQuestion,EnterPlanMode,ExitPlanMode";

  boardEnvironment = lib.optional (config.home.sessionVariables ? BOARD_URL) {
    name = "BOARD_URL";
    value = config.home.sessionVariables.BOARD_URL;
    sensitive = false;
  };

  agentInstances = [
    "claude_conao3"
    "claude_agent001"
    "codex_agent001"
    "codex_agent002"
  ];

  cgpuProvider = endpointSecret: servedModel: {
    npm = "@ai-sdk/openai-compatible";
    name = "cgpu modal";
    options = {
      baseURL = config.[REDACTED-SECRET-TOOL].placeholder.${endpointSecret};
      apiKey = "{file:/home/conao/.config/cgpu/modal/api-key}";
      timeout = 600000;
    };
    models.${servedModel} = {
      name = "${servedModel} (Modal)";
      tool_call = true;
      reasoning = true;
      limit = {
        context = 131072;
        output = 32768;
      };
    };
  };

  cgpuProviderInstance = {
    driver = "opencode";
    displayName = "cgpu modal";
    environment = [
      {
        name = "OPENCODE_CONFIG";
        value = "/home/conao/.config/cgpu/modal/opencode.json";
        sensitive = false;
      }
      {
        name = "OPENCODE_ENABLE_EXA";
        value = "1";
      }
    ]
    ++ boardEnvironment;
    enabled = true;
    config = {
      binaryPath = "${inputs.llm-agents.packages.${system}.opencode}/bin/opencode";
    };
  };

  opencodeAgent001ProviderInstance = {
    driver = "opencode";
    displayName = "OpenCode agent001";
    environment = [
      {
        name = "OPENCODE_DB";
        value = "/home/conao/.agents/.opencode.agent001/opencode.db";
        sensitive = false;
      }
    ]
    ++ boardEnvironment;
    enabled = true;
    config = {
      binaryPath = "/etc/profiles/per-user/conao/bin/opencode.agent001";
    };
  };

  cwireAcp = pkgs.writeShellScriptBin "[REDACTED-REPO]" ''
    export PATH="/etc/profiles/per-user/conao/bin:$PATH"
    exec ${pkgs.python3}/bin/python3 -I ${../../pkgs/[REDACTED-REPO]/agent.py} "$@"
  '';
  cwireHosts = [
    "conao-nixos-helios"
    "conao-nixos-eos"
  ];
  cwireProviders = lib.optionalAttrs (isNixos && builtins.elem hostName cwireHosts) (
    lib.mapAttrs'
      (
        service: label:
        lib.nameValuePair "cwire_${service}" {
          driver = "acpRegistry";
          displayName = label;
          enabled = true;
          config = {
            source = "local";
            commandPath = lib.getExe' cwireAcp "[REDACTED-REPO]";
            commandArgs = [ service ];
          };
        }
      )
      {
        gemini = "Gemini Task";
        duet = "Claude Duet";
        dots = "Dots";
        muse = "Muse";
      }
  );

  devinProviderInstance = {
    driver = "acpRegistry";
    displayName = "Devin";
    enabled = true;
    config = {
      source = "registry";
      agentId = "devin";
      commandPath = "/etc/profiles/per-user/conao/bin/devin";
    };
  };

  antigravityAgent001ProviderInstance = {
    driver = "antigravity";
    displayName = "Antigravity agent001";
    environment = boardEnvironment;
    enabled = true;
    config = {
      authMethod = "oauth-personal";
      binaryPath = lib.getExe' inputs.llm-agents.packages.${system}.antigravity-cli "agy";
    };
  };

  # Initial content of ~/.t3/userdata/settings.json, used only when the
  # file does not exist yet. After that the file is T3 Code's own: the
  # merge below applies only the OpenCode provider instances and keeps every
  # other key as the file holds it.
  t3SettingsSeed = {
    favorites = [
      {
        provider = "opencode_cgpu_modal";
        model = "qwen3-8-27b/qwen3.8-27b";
      }
      {
        provider = "opencode_cgpu_modal";
        model = "qwen3-6-35b-a3b/qwen3.6-35b-a3b";
      }
      {
        provider = "opencode_cgpu_modal";
        model = "qwen3-6-35b-a3b-abliterated/qwen3.6-35b-a3b-abliterated";
      }
    ];
    providerModelPreferences = {
      opencode_textllm = {
        hiddenModels = [ ];
        modelOrder = [
          "text-llm/qwen3.6-35b-a3b"
          "opencode/beam-free"
          "opencode/big-pickle"
          "opencode/crouton-alpha-free"
          "opencode/deepseek-v4.1-flash-free"
          "opencode/flint-40b-free"
          "opencode/glm-5.3-flash-free"
          "opencode/mimo-v2.6-flash-free"
          "opencode/nemotron-3.5-lightning-free"
          "opencode/nemotron-3.5-super-vl-free"
          "opencode/pulse-alpha-free"
        ];
      };
    };
    defaultModelSelection = {
      instanceId = "claude_conao3";
      model = "claude-opus-5-6";
    };
    projectSettingsFolded = true;
    compactIdleThreads = true;
    idleCompaction = "beforeCacheExpires";
    snoozeLimitedThreads = true;
    autoResumeLimitedThreads = true;
    providerInstances = {
      claude_conao3 = {
        driver = "claudeAgent";
        displayName = "Claude conao3";
        environment = boardEnvironment;
        config = {
          homePath = "/home/conao/.agents/.claude.conao3";
          launchArgs = claudeLaunchArgs;
        };
      };
      claude_agent001 = {
        driver = "claudeAgent";
        displayName = "Claude agent001";
        environment = boardEnvironment;
        config = {
          homePath = "/home/conao/.agents/.claude.agent001";
          launchArgs = claudeLaunchArgs;
        };
      };
      codex_agent001 = {
        driver = "codex";
        displayName = "Codex agent001";
        environment = boardEnvironment;
        config = {
          homePath = "/home/conao/.agents/.codex.agent001";
        };
      };
      codex_agent002 = {
        driver = "codex";
        displayName = "Codex agent002";
        environment = boardEnvironment;
        config = {
          homePath = "/home/conao/.agents/.codex.agent002";
        };
      };
      opencode_cgpu_modal = cgpuProviderInstance;
      opencode_agent001 = opencodeAgent001ProviderInstance;
      acp_devin = devinProviderInstance;
      antigravity_agent001 = antigravityAgent001ProviderInstance;
    };
  };

  t3SettingsSeedFile = pkgs.writeText "t3-settings-seed.json" (builtins.toJSON t3SettingsSeed);

  # A programs.agents force op (nix-agents merge.jq format): replaces
  # the OpenCode provider instance subtrees, the Claude launch arguments
  # and the Claude / Codex environment, keeps every other key.
  t3SettingsOps = pkgs.writeText "t3-settings-ops.json" (
    builtins.toJSON (
      [
        {
          op = "force";
          path = [
            "providerInstances"
            "opencode_agent001"
          ];
          value = opencodeAgent001ProviderInstance;
        }
        {
          op = "force";
          path = [
            "providerInstances"
            "acp_devin"
          ];
          value = devinProviderInstance;
        }
        {
          op = "force";
          path = [
            "providerInstances"
            "antigravity_agent001"
          ];
          value = antigravityAgent001ProviderInstance;
        }
      ]
      ++
        map
          (instance: {
            op = "force";
            path = [
              "providerInstances"
              instance
              "config"
              "launchArgs"
            ];
            value = claudeLaunchArgs;
          })
          [
            "claude_conao3"
            "claude_agent001"
          ]
      ++ map (instance: {
        op = "force";
        path = [
          "providerInstances"
          instance
          "environment"
        ];
        value = boardEnvironment;
      }) agentInstances
      ++ [
        {
          op = "force";
          path = [ "threadTitleInstructions" ];
          value = threadTitleInstructions;
        }
        {
          op = "force";
          path = [ "textGenerationModelSelection" ];
          value = {
            instanceId = "claude_conao3";
            model = "claude-haiku-5-5";
          };
        }
      ]
      ++ lib.mapAttrsToList (name: value: {
        op = "force";
        path = [
          "providerInstances"
          name
        ];
        inherit value;
      }) cwireProviders
      ++ lib.optional isNixos {
        op = "force";
        path = [
          "providerInstances"
          "opencode_cgpu_modal"
        ];
        value = cgpuProviderInstance;
      }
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
  imports = [ inputs.[REDACTED-SECRET-TOOL]-nix.homeManagerModules.[REDACTED-SECRET-TOOL] ];

  home.packages = [
    t3codePackages.t3code
    t3codePackages.t3code-desktop
  ];

  [REDACTED-SECRET-TOOL] = lib.mkIf isNixos {
    defaultSopsFile = ../../[REDACTED-SECRETS]/secrets.yaml;
    age.keyFile = "/home/conao/.config/[REDACTED-SECRET-TOOL]/age/keys.txt";

    secrets = {
      "cgpu-modal-api-key" = { };
      "exa-api-key" = { };
      "nexus-agent002-api-key" = { };
      "boundless-agent001-api-key" = { };
      "gcp-pick-model-decision-sa" = { };
      "kaggle-api-token" = { };
      "elevenlabs-api-key" = { };
      "elevenlabs-gen-api-key" = { };
      "fish-audio-api-key" = { };
      "fish-audio-gen-api-key" = { };
      "vercel-ai-gateway-key" = { };
      "aws-conao3-billing-creds" = { };
      "aws-[REDACTED]-billing-creds" = { };
      "cgpu-modal-endpoint-qwen3-6-35b-a3b" = { };
      "cgpu-modal-endpoint-qwen3-8-27b" = { };
      "cgpu-modal-endpoint-qwen3-6-35b-a3b-abliterated" = { };
    };

    templates."cgpu-opencode-json" = {
      mode = "0600";
      path = "/home/conao/.config/cgpu/modal/opencode.json";
      content = builtins.toJSON {
        "$schema" = "https://opencode.ai/config.json";
        agent = {
          minimal = {
            mode = "primary";
            description = "Minimal system prompt without OpenCode's default CLI instructions";
            prompt = "Answer the user's request directly and accurately. Use file and shell tools only when needed for the task.";
          };
        };
        provider = {
          "qwen3-6-35b-a3b-abliterated" =
            cgpuProvider "cgpu-modal-endpoint-qwen3-6-35b-a3b-abliterated" "qwen3.6-35b-a3b-abliterated";
          "qwen3-6-35b-a3b" = cgpuProvider "cgpu-modal-endpoint-qwen3-6-35b-a3b" "qwen3.6-35b-a3b";
          "qwen3-8-27b" = cgpuProvider "cgpu-modal-endpoint-qwen3-8-27b" "qwen3.8-27b";
        };
      };
    };
  };

  home.activation = {
    # The decrypted secret paths are runtime paths, so they cannot be
    # home.file sources. Link them into place after activation instead.
    linkAgentSecrets = lib.mkIf isNixos (
      lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        $DRY_RUN_CMD mkdir -p /home/conao/.config/cgpu/modal /home/conao/.config/exa /home/conao/.config/nexus /home/conao/.config/boundless /home/conao/.config/gcp /home/conao/.config/elevenlabs /home/conao/.config/fish-audio /home/conao/.config/[REDACTED-APP] /home/conao/.config/aws-billing /home/conao/.kaggle
        $DRY_RUN_CMD chmod 0700 /home/conao/.config/nexus /home/conao/.config/boundless /home/conao/.config/gcp /home/conao/.config/elevenlabs /home/conao/.config/fish-audio /home/conao/.config/[REDACTED-APP] /home/conao/.config/aws-billing /home/conao/.kaggle
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."cgpu-modal-api-key".path
        } /home/conao/.config/cgpu/modal/api-key
        $DRY_RUN_CMD ln -sf ${config.[REDACTED-SECRET-TOOL].secrets."exa-api-key".path} /home/conao/.config/exa/key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."nexus-agent002-api-key".path
        } /home/conao/.config/nexus/agent002.key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."boundless-agent001-api-key".path
        } /home/conao/.config/boundless/agent001.key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."gcp-pick-model-decision-sa".path
        } /home/conao/.config/gcp/pick-model-decision-sa.json
        $DRY_RUN_CMD ln -sf ${config.[REDACTED-SECRET-TOOL].secrets."kaggle-api-token".path} /home/conao/.kaggle/access_token
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."elevenlabs-api-key".path
        } /home/conao/.config/elevenlabs/api-key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."elevenlabs-gen-api-key".path
        } /home/conao/.config/elevenlabs/gen-api-key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."fish-audio-api-key".path
        } /home/conao/.config/fish-audio/api-key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."fish-audio-gen-api-key".path
        } /home/conao/.config/fish-audio/gen-api-key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."vercel-ai-gateway-key".path
        } /home/conao/.config/[REDACTED-APP]/ai-gateway.key
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."aws-conao3-billing-creds".path
        } /home/conao/.config/aws-billing/conao3.json
        $DRY_RUN_CMD ln -sf ${
          config.[REDACTED-SECRET-TOOL].secrets."aws-[REDACTED]-billing-creds".path
        } /home/conao/.config/aws-billing/[REDACTED].json
      ''
    );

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
