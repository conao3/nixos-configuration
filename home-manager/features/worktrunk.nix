{ ... }:
{
  programs.worktrunk.enable = true;

  # 新規 worktree 作成時に primary worktree のローカル独自版 (CLAUDE.md, AGENTS.md,
  # .mcp.json, .claude/ 配下) をコピーし、skip-worktree を立てて git status に出さない
  # ようにする。詳細: ~/.agents/share/notes/playbook/git-ignore-claude-config.md
  xdg.configFile."worktrunk/config.toml" = {
    force = true;
    source = ../../vug/files/.config/worktrunk/config.toml;
  };
}
