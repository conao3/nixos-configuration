# AGENTS.md

## 毎セッション開始時

作業や回答の前に [sanmemory MCP](https://sanmemory.sancode.dev/mcp) の `memory_read(path="personal/AGENTS.md")` で共通起動プロトコルを全文読み、指定された文書の読み込みと手順を実行する。取得できない場合はエラーを報告し、未確認の権限を仮定しない。

この入口は Home Manager が配布する。入口の変更は `~/ghq/github.com/conao3/nixos-configuration/home-manager/features/claude/AGENTS.md` と `make switch` で行う。
