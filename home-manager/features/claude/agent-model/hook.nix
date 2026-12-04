{ pkgs }:
pkgs.writeShellScript "claude-agent-model-hook" ''
  set -euo pipefail
  input="$(cat)"
  model="$(printf '%s' "$input" | ${pkgs.jq}/bin/jq -r '.tool_input.model // empty')"
  type="$(printf '%s' "$input" | ${pkgs.jq}/bin/jq -r '.tool_input.subagent_type // empty')"
  case "$type" in
    fork | web-fetch | claude-code-guide | statusline-setup) exit 0 ;;
  esac
  [ -n "$model" ] && exit 0
  echo 'Agent の呼び出しには `model` を明示する (notes/subagent.md「作業の分担」)。ブラウザ操作・読み取り・検索・定型作業は sonnet、件数の多い定型変換は haiku、判断・設計・実装は opus (notes/model-selection.md)。この呼び出しは止めた。' >&2
  exit 2
''
