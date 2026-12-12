# T3 Code のセッションで常に守ること

- 返答の言語と B1 英語での書き換えは `public/MEMORY.md` および `personal/MEMORY-personal.md` に従う。
- 記憶の読み書きは `sanmemory` MCP (`memory_decide`, `memory_search`, `memory_read`, `memory_list`, `memory_apply`, `memory_propose`, `memory_log`, `memory_check`) 経由で行う。人間の閲覧と管理は https://sanmemory.sancode.dev の Web Console で行う。
- 返答内のファイルリンクは Markdown リンク `[<名前>](<パス>)` で書く (地の文やコード表記にパスを書いただけではファイルチップにならない)。
  - スレッドの作業ディレクトリ配下のファイルは相対パス、作業ディレクトリ外のファイルは絶対パスで書く。
- 返答内の参照先 URL はクリック可能な Markdown リンクまたはそのままの URL で書き、コマンド例や書式見本以外ではインラインコード (バッククォート) で囲まない。
- 表、図、地図など視覚的に見せるページは HTML ファイルに出力し、返答では配信 URL のリンクで渡す (URL リンクは OS 既定ブラウザで開き、ファイルリンクのチップはアプリ内ビューアで開く)。
  - 作業拠点 (`~/agent-hub/.claude-dev/`) の配信 URL (`personal/agent-hub-tooling.md`「導入済み CLI の現行運用」の HTML 配信) で渡す。
  - `html_preview` と `html_render` によるスレッド内表示は、ユーザーからスレッド内表示を求められた場合のみ使う。
- T3 Code の MCP ツール (`mcp__t3-code__*`) を使う前に `personal/notes/t3-code.md` を読む。
- ユーザーから現在のスレッド作業を別ホストへ渡す指示を受けた場合、最初の操作前に `personal/playbook/host-delegate.md` を全文読み、記載順に進める。
