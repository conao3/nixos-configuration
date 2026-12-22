{
  inputs,
  pkgs,
  system,
}:
let
  llmAgents = inputs.llm-agents.packages.${system};
  llmAgentsPkgs = inputs.llm-agents.inputs.nixpkgs.legacyPackages.${system};
  orchestrationPromptCmd = pkgs.writeShellScript "t3-orchestration-prompt" ''
    script="$HOME/ghq/github.com/conao3/nixos-configuration/pkgs/pick-model/pick-model.py"
    if [ -f "$script" ]; then
      exec ${pkgs.python3}/bin/python3 "$script" prompt
    fi
  '';
  promptFilterCmd = pkgs.writeShellScript "t3-prompt-filter-plugin" ''
    script="$HOME/ghq/github.com/conao3/nixos-configuration/pkgs/t3-prompt-filter/t3-prompt-filter.py"
    if [ -f "$script" ]; then
      exec ${pkgs.python3}/bin/python3 "$script" "$@"
    fi
  '';
  delegateRouteCmd = pkgs.writeShellScript "t3-delegate-route" ''
    script="$HOME/ghq/github.com/conao3/nixos-configuration/pkgs/pick-model/pick-model.py"
    if [ -f "$script" ]; then
      exec ${pkgs.python3}/bin/python3 "$script" route "$@"
    fi
  '';
  defaultMcpDisabledTools = builtins.concatStringsSep "," [
    "preview_*"
    "t3_preview_*"
    "html_preview"
    "html_render"
    "device_*"
    "pull_request_*"
    "link_pull_request*"
    "unlink_pull_request*"
    "list_thread_pull_requests"
    "watch_pull_request"
    "unwatch_pull_request"
    "ci_logs"
    "ci_rerun"
    "write_pull_request_guides"
    "read_pull_request_guide"
    "list_issues"
    "read_issue"
    "create_issue"
    "comment_on_issue"
    "set_issue_state"
    "link_issue"
    "unlink_issue"
    "list_thread_issues"
    "request_secret"
    "send_to_user"
    "t3_pending_request"
    "t3_environment_link"
    "t3_environment_unlink"
    "t3_environment_preferences_update"
    "t3_thread_update"
    "t3_attachment_prepare_upload"
    "t3_attachment_discard"
    "t3_thread_send_attachments"
    "t3_background_wait"
    "t3_workflow_stop"
    "t3_queue"
    "t3_thread_transfer"
    "t3_submit_output"
    "create_threads"
    "t3_project_read"
    "t3_project_create"
    "t3_project_update"
    "t3_project_delete"
    "t3_project_clone"
    "t3_theme_*"
  ];
  t3code = llmAgents.t3code.override {
    codex = pkgs.callPackage ./codex.nix { fallbackPackage = llmAgents.codex; };
    t3code-unwrapped =
      (llmAgentsPkgs.callPackage ./t3code-unwrapped.nix {
        flake = inputs.llm-agents;
        inherit (llmAgents) formatelf versionCheckHomeHook;
      }).overrideAttrs
        (old: {
          patches = (old.patches or [ ]) ++ [
            ./t3code-full-access-no-approval.patch
            ./t3code-codex-full-access-no-approval.patch
            ./t3code-done-thread-traversal.patch
            ./t3code-sidebar-host-filter.patch
            ./t3code-sidebar-row-host-chip.patch
            ./t3code-title-regenerate-every-10-messages.patch
            ./t3code-user-message-jump.patch
            ./t3code-environment-label-aliases.patch
            ./t3code-no-inline-visuals.patch
            ./t3code-dynamic-orchestration-prompt.patch
            ./t3code-no-history-swipe.patch
            ./t3code-file-markdown-table-sort.patch
            ./t3code-file-find.patch
            ./t3code-sidebar-launched-threads.patch
            ./t3code-thread-cli-environment.patch
            ./t3code-thread-cli-send-mode.patch
            ./t3code-thread-cli-configure.patch
            ./t3code-no-sidebar-settle-button.patch
            ./t3code-release-sessions-on-instance-reload.patch
            ./t3code-toggle-system-prompt.patch
            ./t3code-mcp-tool-policy.patch
            ./t3code-no-choice-tools.patch
            ./t3code-antigravity-hooks.patch
            ./t3code-search-sort-order.patch
            ./t3code-prompt-filter.patch
            ./t3code-new-thread-default-host.patch
            ./t3code-delegate-task-auto-route.patch
            ./t3code-opencode2-wait-for-config.patch
            ./t3code-tokens-per-second.patch
          ];
          postPatch = (old.postPatch or "") + ''
            substituteInPlace packages/provider-core/src/server/orchestrationInstructions.ts \
              --replace-fail \
                'const DEFAULT_DYNAMIC_ORCHESTRATION_PROMPT_COMMAND = "";' \
                'const DEFAULT_DYNAMIC_ORCHESTRATION_PROMPT_COMMAND = "${orchestrationPromptCmd}";'
            substituteInPlace apps/server/src/promptFilter/PromptFilterService.ts \
              --replace-fail \
                'const DEFAULT_PROMPT_FILTER_COMMAND = "";' \
                'const DEFAULT_PROMPT_FILTER_COMMAND = "${promptFilterCmd}";'
            substituteInPlace packages/provider-core/src/server/mcpToolPolicy.ts \
              --replace-fail \
                'const DEFAULT_MCP_DISABLED_TOOLS = "";' \
                'const DEFAULT_MCP_DISABLED_TOOLS = "${defaultMcpDisabledTools}";'
            substituteInPlace apps/server/src/mcp/delegateTaskAutoRoute.ts \
              --replace-fail \
                'const DEFAULT_DELEGATE_ROUTE_COMMAND = "";' \
                'const DEFAULT_DELEGATE_ROUTE_COMMAND = "${delegateRouteCmd}";'
          '';
        });
  };
in
{
  inherit t3code;
  t3code-desktop = llmAgents.t3code-desktop.override { inherit t3code; };
}
