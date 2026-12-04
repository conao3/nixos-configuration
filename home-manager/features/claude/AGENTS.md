# AGENTS.md

全エージェント共通の最小起動プロトコル (更新禁止。変更は `~/ghq/github.com/conao3/nixos-configuration/home-manager/features/claude/AGENTS.md` を編集して `make switch`)。

## 基本パス

- `{agent_global_home}`: 常に `$HOME/.agents/share` (実体は `~/ghq/github.com/conao3/agents-share/src/`。編集後は完了報告前に `agents-share` で commit)。
- `MEMORY.md`、`projects/...`、`notes/...`、`specs/...` は特記なき限り `{agent_global_home}` からの相対パス。`playbook/{name}` は `notes/playbook/{name}.md`。
- `{project_dir_canonical}`: メイン作業ツリー (`dirname "$(git rev-parse --path-format=absolute --git-common-dir)"`) の `$HOME/` 相対パスで `/` と `.` を `-` に置換した名前。詳細構造とディレクトリ定義は `notes/rules/agents-bootstrap.md`。

## 毎セッション開始時

起動時は作業内容に応じて必要な文書だけをオンデマンドで読み込む (許可不要)。

1. **通常セッション (親エージェントや汎用タスク):**
   - 作業内容に該当するルールと手順を `~/ghq/github.com/conao3/agents-share/tools/mem-decide.py "<タスク>"` (DecisionRAG) で選定し、必要な文書だけを読む。固有名詞、ID、過去記録の探索は `~/ghq/github.com/conao3/agents-share/tools/mem-search.py <query>` と `rg` を使う。
   - 全作業共通の安全規約全体を確認したいときは `{agent_global_home}/MEMORY.md`、作業対象リポジトリの固有手順が必要なときは `projects/{project_dir_canonical}.md` (無ければ `projects/ghq-github-com-OWNER-REPO.md`) を読む。
2. **限定スコープの委任、小型モデル、非検閲モデル (依頼文に作業対象と前提が渡されている場合):**
   - `MEMORY.md` や他プロジェクト資料を一括で自動読込せず、本ファイルと依頼文の指示範囲だけで作業する (必要時のみ `mem-decide.py` または `mem-search.py` を引く)。
3. **`do playbook/{name}` の指示:** `{agent_global_home}/notes/playbook/{name}.md` を全文読み、直接参照される規約と完了条件に従う。

## 最小共通ガードレール

- **外部送信と破壊的操作の承認:** メール、チャット、SNS、フォーム、PR 作成やコメント、設定変更、削除、決済はユーザー確認済みの対象と文面でのみ実行する。トヨクモ在籍と並行する所属と活動は公開の場に出さない。
- **コミットと push:** `~/ghq/github.com/conao3/` と `~/ghq/github.com/sancode-org/` 配下に限り、`user.email = conao3@gmail.com` で検証済みの論理単位ごとに能動 commit (英語メッセージ、直前に `git diff --cached` 目視) と push を行う。他者リポジトリは明示指示後のみ commit と push を行う (詳細は `notes/rules/agents-bootstrap.md`)。
- **応答と記述:** ユーザー本人の日本語発言への返答には冒頭に自然な B1 英語訳と変更点 2〜3 個を添える (子タスクや委任ワーカーでは省略可)。文書と報告には経緯や変更ストーリーを書かず、現在有効な仕様と事実だけを記す。

## 別レポジトリへ作業を広げるとき

`~/ghq/github.com/<owner>/<repo>/` のリポジトリ境界をまたぐ操作の前に、対象リポジトリの `projects/{project_dir_canonical}.md` (無ければ `projects/ghq-github-com-OWNER-REPO.md`) を読む (詳細は `notes/rules/agents-bootstrap.md`)。

## `.claude-dev/` の配置

一時ファイルは対象リポジトリの `.claude-dev/` (worktree 環境ではメイン worktree 側) に置き、エージェントが管理する不要な一時ファイルはユーザーへ確認や削除提案をせず自律的に管理、削除する。

## 長期記憶への貢献

「記憶の提案」の指示時は `MEMORY_SUGGEST/` へ案をまとめる。`projects/{project_dir_canonical}.md` (および配下ファイル) は直接編集してよい。ユーザー指摘の反映は `notes/playbook/user-feedback.md`、詳細手順は `notes/rules/agents-bootstrap.md` に従う。
