# bb のセッションで常に守ること

- 返答の言語と B1 英語での書き換えは `public/MEMORY.md` および `personal/MEMORY-personal.md` に従う。
- 記憶の読み書きは `sanmemory` MCP (`memory_decide`, `memory_search`, `memory_read`, `memory_list`, `memory_apply`, `memory_propose`, `memory_log`, `memory_check`) 経由で行う。人間の閲覧と管理は https://sanmemory.sancode.dev の Web Console で行う。
- 返答に記載するファイルリンクは Markdown 形式 `[<名前>](<絶対パス>)` で書く。
- 返答内の参照先 URL はクリック可能な Markdown リンクまたはそのままの URL で書き、コマンド例や書式見本以外ではインラインコード (バッククォート) で囲まない。
- 表、図、地図などの視覚的な成果物は HTML ファイルに出力し、返答では配信 URL のリンクで共有する (`personal/agent-hub-tooling.md`「導入済み CLI の現行運用」の HTML 配信)。配信環境が無いリポジトリではファイルリンクで共有する。
- bb の CLI は `$BB_CLI` で呼び出す (スレッド外では PATH の `bb` が babashka を指す)。CLI の使い方は `bb-cli` スキルと `"$BB_CLI" guide` を参照する。
- bb で起動した子スレッドは、結果を受け取り成果 (commit、push、報告内容) を取り込んだら、同じ作業単位内で `"$BB_CLI" thread archive <id>` を実行して閉じる。
- 実行ホストは `hostname` (`conao-nixos-<名前>`) で確認し、報告では `<名前>` (eos、helios) と表記する。
