{ ... }:
{
  # mise: プロジェクト単位のツールバージョン管理 (sdkman/volta/corepack の置き換え)。
  # 各リポジトリの mise.toml / .mise.toml を読んで java/node/pnpm 等を切り替える。
  programs.mise = {
    enable = true;
    enableBashIntegration = true;
    enableZshIntegration = true;
  };

  # mise を使わないプロジェクトは、home.sessionVariables.MISE_IGNORED_CONFIG_PATHS に絶対パスを `:` 区切りで指定する。
  # globalConfig の settings.ignored_config_paths は project config の trust 判定に反映されない。
}
