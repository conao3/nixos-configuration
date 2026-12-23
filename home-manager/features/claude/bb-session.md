# bb のセッションで常に守ること

- セッション開始時に [sanmemory MCP](https://sanmemory.sancode.dev/mcp) の `memory_read(path="personal/AGENTS.md")` で共通起動プロトコルを全文読み、指定された文書の読み込みと手順を実行する。取得済みなら再読不要。
- 返答に記載するファイルリンクは Markdown 形式 `[<名前>](<絶対パス>)` で書く。
- 返答内の参照先 URL はクリック可能な Markdown リンクまたはそのままの URL で書き、コマンド例や書式見本以外ではインラインコード (バッククォート) で囲まない。
- 文書、コード、PR、報告には現在有効な仕様とあるべき状態だけを書き、変更履歴や経緯を書かない。
- 完了を報告する前に、依頼範囲の残作業がないかを 1 回自己確認し、権限内で直せるものは直してから返答する。
- 返答と文書に U+00B7、U+30FB、U+2014 の記号を使わない。
- 表、図、地図などの視覚的な成果物は HTML ファイルに出力し、返答では配信 URL のリンクで共有する (`personal/agent-hub-tooling.md`「導入済み CLI の現行運用」の HTML 配信)。配信環境が無いリポジトリではファイルリンクで共有する。
- bb の CLI は `$BB_CLI` で呼び出す (スレッド外では PATH の `bb` が babashka を指す)。CLI の使い方は `bb-cli` スキルと `"$BB_CLI" guide` を参照する。
- 子スレッドへの委任は `delegate_task` ツール (または `"$BB_CLI" delegate spawn`) を provider とモデルを指定せずに呼び、`pick-model route` の自動選択に任せる。`--provider` と `--model` はユーザーがモデルを指定した場合だけ明示する。
- bb で起動した子スレッドは、結果を受け取り成果 (commit、push、報告内容) を取り込んだら、同じ作業単位内で `"$BB_CLI" thread archive <id>` を実行して閉じる。
- 実行ホストは `hostname` (`conao-nixos-<名前>`) で確認し、報告では `<名前>` (eos、helios) と表記する。
