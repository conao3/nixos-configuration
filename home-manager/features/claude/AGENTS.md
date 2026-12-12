# AGENTS.md

全エージェント共通の最小起動プロトコル (更新禁止。変更は `~/ghq/github.com/conao3/nixos-configuration/home-manager/features/claude/AGENTS.md` を編集して `make switch`)。

## 記憶ストア (`sanmemory` MCP)

- 記憶の読み書きは `sanmemory.sancode.dev` の `sanmemory` MCP サーバー経由で行う (`memory_decide`, `memory_search`, `memory_read`, `memory_list`, `memory_apply`, `memory_propose`, `memory_log`, `memory_check`)。人間の閲覧と管理は https://sanmemory.sancode.dev の Web Console で行う。
- 4 階層構造:
  - `public/`: 汎用ルール、言語とツールの手順、公開 OSS 知見 (`public/MEMORY.md` 等)。
  - `clients/<client>/`: 組織とクライアント単位の隔離領域 (`clients/sancode/products/<product>/`、`clients/sancode/corp/` 等)。
  - `personal/`: 個人タスク (`TODO*.md`、`ROUTINE*.md`)、日記、生活、アカウント、未分類。
  - `inbox/<scope>/`: 提案の承認時に保存先を指定しなかった文書。未処理の提案は Web Console の提案一覧で確認する。

## 毎セッション開始時

起動時は作業内容に応じて必要な文書だけをオンデマンドで読み込む (許可不要)。

1. **通常セッション (親エージェントや汎用タスク):**
   - `memory_decide(task: "<タスク>")` で該当文書を選定し、`memory_read` で必要な文書だけを読む。固有名詞、ID、過去記録の探索は `memory_search` を使う。
   - 共通の安全規約は `public/MEMORY.md` (および個人環境規約は `personal/MEMORY-personal.md`) を読む。
2. **限定スコープの委任、小型モデル、非検閲モデル (依頼文に作業対象と前提が渡されている場合):**
   - 記憶を一括ロードせず、本ファイルと依頼文の指示範囲だけで作業する (必要時のみ `memory_decide` または `memory_search` を引く)。
3. **`do playbook/{name}` の指示:** `personal/playbook/{name}.md` を `memory_read` で全文読み、直接参照される規約と完了条件に従う。

## 最小共通ガードレール

- **外部送信と破壊的操作の承認:** メール、チャット、SNS、フォーム、PR 作成やコメント、設定変更、削除、決済はユーザー確認済みの対象と文面でのみ実行する。本業在籍と並行する所属と活動は公開の場に出さない。
- **ログイン済みブラウザ操作:** 個人ログイン済みサイトの閲覧・操作には T3 Code の `preview_*` を使わず、`PATH` 上の `chrome-devtools` CLI (`--profile conao3`) を使う (手順は `personal/notes/chrome-devtools.md`)。
- **コミットと push:** `~/ghq/github.com/conao3/` と `~/ghq/github.com/sancode-org/` 配下に限り、`user.email = conao3@gmail.com` で検証済みの論理単位ごとに能動 commit (英語メッセージ、直前に `git diff --cached` 目視) と push を行う。他者リポジトリは明示指示後のみ commit と push を行う。
- **Clojure:** 全プロジェクトで探索は `cljember code slice --symbols ns/fn --output text`、`deps.edn` の JVM 評価・反復テストは `cljember repl eval-code --code '…'` と `cljember test run-changed --output text` を使う。必要に応じ `nix develop` を使う。単体スクリプトは `cljember agent hook-post-edit` で構文を確認する。テスト 0 件は個別に確認し、最終検証と性能測定は既存の手順を維持する。
- **効率的な読み書きと文脈隔離:** 既知シンボルや複数箇所は `git grep -n` / `rg -n` と 1 回の `sed -n` でまとめて読み (初期探索・6 ファイル程度・画像/PDF は並列 `read_file`)、反復的な編集 (1 ファイル 3 箇所以上または 3 ファイル以上) は `assert s.count(old) == 1` 付きの単一 `python3` スクリプトで一括置換する。20 ファイル以上の実装は論理単位でサブエージェントへ委任する (`public/notes/efficient-code-editing.md`)。
- **応答と記述:** ユーザー本人の日本語発言への返答には冒頭に自然な B1 英語訳と変更点 2〜3 個を添える (子タスクでは省略可)。文書と報告には経緯や変更ストーリーを書かず現在有効な仕様と事実だけを記す。判断を仰ぐときは質問ツールを使わず地の文で選択肢、採択案、理由を示す。参照先 URL はクリック可能なリンクで書き、インラインコードで囲まない。

## 別リポジトリへ作業を広げるとき

`~/ghq/github.com/<owner>/<repo>/` のリポジトリ境界をまたぐ操作の前に、`memory_search` または `memory_decide` で対象リポジトリのメモを読む。

## `.claude-dev/` の配置

一時ファイルは対象リポジトリの `.claude-dev/` (個人作業拠点は `~/agent-hub/.claude-dev/`) に置き、エージェントが管理する不要な一時ファイルはユーザーへ確認や削除提案をせず自律的に管理、削除する。

## 長期記憶への貢献

- 記憶の更新は `memory_apply` (CAS etag + 差分 lint + 1 commit)、更新後の検証は `memory_check`、リモートスコープからの提案起票は `memory_propose` を使う。
- ユーザー指摘の反映は `personal/playbook/user-feedback.md` に従う。
