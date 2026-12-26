{
  config,
  pkgs,
  inputs,
  system,
  agentsLib,
  ...
}:
let
  llmAgents = inputs.llm-agents.packages.${system};
  codexPackage = pkgs.callPackage ../../../pkgs/codex.nix { fallbackPackage = llmAgents.codex; };
  fuguProvider = {
    name = "Sakana API";
    base_url = "https://api.sakana.ai/v1";
    env_key = "SAKANA_API_KEY";
    wire_api = "responses";
    stream_idle_timeout_ms = 7200000;
    stream_max_retries = 5;
    request_max_retries = 4;
  };
  agentModelHook = import ./agent-model/hook.nix { inherit pkgs; };
  opGuardHook = import ./op-guard/hook.nix { inherit pkgs; };
  codexShare = config.programs.agents.types.codex.share;
  sharedCodexDirs = pkgs.lib.mapAttrsToList (_: instance: instance.dir) (
    pkgs.lib.filterAttrs (_: instance: instance.type == "codex" && instance.share) (
      config.programs.agents.instances
    )
  );
  hookGroup = matcher: command: {
    inherit matcher;
    hooks = [
      {
        type = "command";
        inherit command;
        timeout = 10;
        async = false;
      }
    ];
  };
  preToolUseHooks = [
    (hookGroup "^(Bash|mcp__.+__(t3_thread_launch|create_threads))$" "${agentModelHook}")
    (hookGroup "^Bash$" "${opGuardHook}")
  ];
  # Codex runs a config.toml hook only when hooks.state holds the hash of its
  # normalized declaration (codex-rs hooks/src/engine/discovery.rs hook_hash).
  hookHash =
    group:
    "sha256:"
    + builtins.hashString "sha256" (builtins.toJSON (group // { event_name = "pre_tool_use"; }));
in
{
  programs.agents.types.codex = {
    # codex 0.158 の TUI は常駐 app-server daemon を要求するが、nix package は
    # standalone installer 形式ではないため起動に失敗する。対話起動と resume / fork には
    # --no-daemon を足す (exec など他のサブコマンドはこの flag を受け付けない)。
    executable = "${pkgs.writeShellScript "codex-no-daemon" ''
      real=${codexPackage}/bin/codex
      case "''${1-}" in
        "" | -*) exec "$real" --no-daemon "$@" ;;
        resume | fork)
          sub=$1
          shift
          exec "$real" "$sub" --no-daemon "$@"
          ;;
        *) exec "$real" "$@" ;;
      esac
    ''}";
    mcp = {
      format = "codex";
      key = "mcp_servers";
      files = [ "config.toml" ];
    };
    files = {
      "config.toml" = {
        onConflict = "overwrite";
        settings =
          { dir }:
          let
            home = config.home.homeDirectory;
            # Codex keys trust by the config path visible to each profile.
            configDirs = [
              dir
            ]
            ++ pkgs.lib.optionals (codexShare.enable && dir == "${home}/${codexShare.dir}") (
              map (profileDir: "${home}/${profileDir}") sharedCodexDirs
            );
          in
          {
            approval_policy = "never";
            history.persistence = "save-all";
            model_reasoning_effort = "medium";
            developer_instructions = ''Run every exec_command call with the shell argument set to "${pkgs.bashInteractive}/bin/bash" and login set to false. Write commands in bash syntax.'';
            sandbox_mode = "danger-full-access";
            features = agentsLib.force {
              goals = true;
              default_mode_request_user_input = false;
            };
            tools.experimental_request_user_input.enabled = false;
            model_providers.sakana = agentsLib.force fuguProvider;
            tui.status_line = [
              "thread-title"
              "model-with-reasoning"
              "context-remaining"
              "current-dir"
            ];
            profiles.fugu = agentsLib.delete;
            projects."${home}/agent-hub".trust_level = "trusted";
            hooks = {
              PreToolUse = agentsLib.force preToolUseHooks;
              state = builtins.listToAttrs (
                pkgs.lib.concatMap (
                  configDir:
                  pkgs.lib.imap0 (index: group: {
                    name = "${configDir}/config.toml:pre_tool_use:${toString index}:0";
                    value.trusted_hash = hookHash group;
                  }) preToolUseHooks
                ) configDirs
              );
            };
          };
      };
      "fugu.json" = {
        strategy = "overwrite";
        source = ./fugu/fugu.json;
      };
      "fugu.config.toml" = {
        strategy = "overwrite";
        settings =
          { dir }:
          {
            model = "fugu";
            history.persistence = "save-all";
            model_reasoning_effort = "high";
            model_provider = "sakana";
            model_catalog_json = "${dir}/fugu.json";
            features = {
              image_generation = false;
              apps = false;
            };
          };
      };
    };
  };

  programs.agents.instances."codex.agent001".extraWrappers."codex.sakana.agent001".makeWrapperArgs = [
    "--add-flags"
    "-p fugu"
  ];
}
