{ pkgs }:
pkgs.writeShellScript "claude-agent-model-hook" ''
  set -euo pipefail
  jq=${pkgs.jq}/bin/jq
  input="$(cat)"
  tool="$(printf '%s' "$input" | $jq -r '.tool_name // empty')"
  missing=""
  case "$tool" in
    Agent | Task)
      case "$(printf '%s' "$input" | $jq -r '.tool_input.subagent_type // empty')" in
        fork | web-fetch | claude-code-guide | statusline-setup) exit 0 ;;
      esac
      [ -n "$(printf '%s' "$input" | $jq -r '.tool_input.model // empty')" ] || missing='Agent の `model`'
      ;;
    mcp__t3-code__delegate_task)
      [ -n "$(printf '%s' "$input" | $jq -r '.tool_input.target.model // empty')" ] || missing='delegate_task の `target.model`'
      ;;
    mcp__t3-code__t3_thread_launch)
      [ -n "$(printf '%s' "$input" | $jq -r '.tool_input.modelSelection.model // empty')" ] || missing='t3_thread_launch の `modelSelection.model`'
      ;;
    mcp__t3-code__create_threads)
      [ "$(printf '%s' "$input" | $jq '[.tool_input.threads[]? | select((.target.model // "") == "")] | length')" = 0 ] || missing='create_threads の各スレッドの `target.model`'
      ;;
    Bash)
      command="$(printf '%s' "$input" | $jq -r '.tool_input.command // empty')"
      if printf '%s\n' "$command" | ${pkgs.gnugrep}/bin/grep -Eq '(^|[;&|(`[:space:]])bb[[:space:]]+thread[[:space:]]+spawn([[:space:]]|$)' \
        && ! printf '%s\n' "$command" | ${pkgs.gnugrep}/bin/grep -Eq '[[:space:]]--model([[:space:]=]|$)'; then
        missing='bb thread spawn の `--model`'
      fi
      ;;
  esac
  [ -z "$missing" ] && exit 0
  echo "$missing を指定していないため止めた。ユーザーがモデルを指定していなければ、作業に合う能力クラスを notes/model-selection.md の表から選び (ブラウザ操作・読み取り・検索・定型作業は sonnet、件数の多い定型変換は haiku、判断・設計・実装は opus)、\`pick-model resolve <クラス>\` で決まるモデルを明示して呼び直す (notes/subagent.md「作業の分担」)。" >&2
  exit 2
''
