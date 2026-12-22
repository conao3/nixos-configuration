{ pkgs }:
pkgs.writeShellScript "agent-model-hook" ''
  set -euo pipefail
  jq=${pkgs.jq}/bin/jq
  format="''${1:-claude}"
  normalized="$($jq -c '
    if has("toolCall") then
      (.toolCall.args // {}) as $a
      | if .toolCall.name == "call_mcp_tool" then
          {tool: ($a.ToolName // ""), input: ($a.Arguments // {} | if type == "string" then (fromjson? // {}) else . end)}
        else
          {tool: (.toolCall.name // ""), input: $a}
        end
    else
      {tool: (.tool_name // "" | sub("^mcp__.+__"; "")), input: (.tool_input // {})}
    end
    | .command = (.input.command // .input.CommandLine // "" | if type == "array" then join(" ") else tostring end)
  ')"
  bb_spawn=""
  missing="$(printf '%s' "$normalized" | $jq -r '
    def blank: . == null or . == "";
    .input as $i
    | if (.tool == "Agent" or .tool == "Task") then
        if ($i.subagent_type // "" | IN("fork", "web-fetch", "claude-code-guide", "statusline-setup")) then ""
        elif ($i.model | blank) then "Agent の `model`" else "" end
      elif .tool == "invoke_subagent" then
        if ($i.Model | blank) or $i.Model == "inherit" then "invoke_subagent の `Model` (inherit 以外)" else "" end
      elif .tool == "t3_thread_launch" then
        if ($i.modelSelection.model | blank) then "t3_thread_launch の `modelSelection.model`" else "" end
      elif .tool == "create_threads" then
        if [$i.threads[]? | select(.target.model | blank)] | length > 0 then "create_threads の各スレッドの `target.model`" else "" end
      else "" end
  ')"
  if [ -z "$missing" ]; then
    command="$(printf '%s' "$normalized" | $jq -r '.command')"
    if printf '%s\n' "$command" | ${pkgs.gnugrep}/bin/grep -Eq '(^|[;&|(`[:space:]])["'"'"']?(\$\{?BB_CLI\}?|[^[:space:]]*/bb|bb)["'"'"']?[[:space:]]+thread[[:space:]]+spawn([[:space:]]|$)' \
      && ! printf '%s\n' "$command" | ${pkgs.gnugrep}/bin/grep -Eq '[[:space:]]--model([[:space:]=]|$)'; then
      missing='bb thread spawn の `--model`'
      bb_spawn=1
    fi
  fi
  [ -z "$missing" ] && exit 0
  tool_name="$(printf '%s' "$normalized" | $jq -r '.tool')"
  if [ "$tool_name" = "t3_thread_launch" ] || [ "$tool_name" = "create_threads" ]; then
    message="$missing を指定していないため止めた。新規スレッドは、ユーザーが別モデルを指定していない限り現在のスレッドと同じモデルで起動する (t3_thread_configure で確認したモデルを明示して呼び直す。notes/t3-code.md「選び方の規則」)。"
  elif [ -n "$bb_spawn" ]; then
    message="$missing を指定していないため止めた。子スレッドへの委任は \`delegate_task\` ツールか \`\"\$BB_CLI\" delegate spawn --prompt '<依頼>'\` を provider とモデルを省略して呼ぶ (\`pick-model route\` がモデルを選ぶ)。ユーザーがモデルを指定した場合は \`--provider\` と \`--model\` を明示して呼び直す。"
  else
    message="$missing を指定していないため止めた。ユーザーがモデルを指定していなければ、作業に合う能力クラスを notes/model-selection.md の表から選び (ブラウザ操作・読み取り・検索・定型作業は sonnet、件数の多い定型変換は haiku、判断・設計・実装は opus)、\`pick-model resolve <クラス>\` で決まるモデルを明示して呼び直す (notes/subagent.md「作業の分担」)。"
  fi
  case "$format" in
    agy)
      if [ "$tool_name" != "t3_thread_launch" ] && [ "$tool_name" != "create_threads" ] && [ -z "$bb_spawn" ]; then
        message="$message invoke_subagent の Model は、件数の多い定型変換なら flash_lite、読み取り・検索・ブラウザ操作なら flash、判断・設計・実装なら pro を選ぶ。"
      fi
      $jq -nc --arg m "$message" '{decision: "deny", reason: $m}'
      ;;
    *)
      echo "$message" >&2
      exit 2
      ;;
  esac
''
