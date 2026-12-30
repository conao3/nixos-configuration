{
  config,
  inputs,
  lib,
  pkgs,
  system,
  ...
}:
let
  cfg = config.conao3.agentBoard;
  inherit (cfg)
    boardUrl
    host
    hosts
    serveOn
    slots
    ;
  vb = pkgs.callPackage ../../pkgs/vercel-board.nix { };
  t3 = (import ../../pkgs/t3code.nix { inherit inputs pkgs system; }).t3code;
  bb = "${inputs.llm-agents.packages.${system}.bb-app}/bin/bb";
  server = pkgs.writeShellApplication {
    name = "agent-board-server";
    runtimeInputs = [
      pkgs.python3
      t3
      vb
    ];
    text = "exec python3 ${../../pkgs/agent-board-server.py}";
  };
  viewUrl = if serveOn != null then "https://${serveOn}" else lib.removeSuffix "/api/board" boardUrl;
  environment = [
    "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin"
    "BOARD_URL=${boardUrl}"
    "BOARD_PROFILE=server-${host}"
    "AGENT_BOARD_HOST=${host}"
    "AGENT_BOARD_HOSTS=${pkgs.writeText "agent-board-hosts.json" (builtins.toJSON hosts)}"
    "AGENT_BOARD_SLOTS=${
      pkgs.writeText "agent-board-slots.json" (
        builtins.toJSON (
          lib.genAttrs (
            hosts
            ++ [
              "claudecodeweb"
              "codexcloud"
            ]
          ) (h: slots.${h} or 5)
        )
      )
    }"
    "AGENT_BOARD_VIEW=${viewUrl}"
    "AGENT_BOARD_BB=${bb}"
    "AGENT_BOARD_CLAUDE_CONFIG_DIR=%h/.agents/.claude.conao3"
    "AGENT_BOARD_CODEX_HOME=%h/.agents/.codex.agent001"
  ]
  ++ lib.optional (
    cfg.codexCloudEnvironment != null
  ) "AGENT_BOARD_CODEX_CLOUD_ENV=${cfg.codexCloudEnvironment}"
  ++ lib.optional (cfg.promptDir != null) "AGENT_BOARD_PROMPT_DIR=${cfg.promptDir}";
in
{
  options.conao3.agentBoard = {
    host = lib.mkOption {
      type = lib.types.str;
      default = "localhost";
      description = "Label of this host on the board.";
    };
    boardUrl = lib.mkOption {
      type = lib.types.str;
      default = "http://127.0.0.1:4100/api/board";
      description = "API of the board.";
    };
    serveOn = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "host.example.ts.net";
      description = "Tailnet name that serves the board. Set it only on the host that runs the board.";
    };
    hosts = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Hosts whose tasks the server runs.";
    };
    slots = lib.mkOption {
      type = lib.types.attrsOf lib.types.int;
      default = { };
      description = "Tasks that run at the same time per host. A host without a value runs 5.";
    };
    codexCloudEnvironment = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Environment id for `codex exec --cloud`.";
    };
    promptDir = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = "Directory with the texts that pkgs/agent-board-server.py adds to the worker prompts.";
    };
  };

  config.home.packages = [ vb ];
  config.home.sessionVariables.BOARD_URL = boardUrl;

  # Vercel Board (エージェントの仕事の列)。board は 1 ホストの `vb serve` を Tailscale Serve で tailnet に出し、
  # board のホストの agent-board-server が、hosts のどれかを host のラベルに持つ着手可のタスクを、ホストごとに同時に slots のそのホストの件数 (slots に無いホストは 5 件) まで取り、harness のラベル (無ければ bb にして記録する) のエージェントをそのホストで起動する。bb のエージェントは、チャンネル work/<repo> の repo の bb のプロジェクト (無ければ作る) に、新しい worktree で立て、完了したタスクのスレッドを archive する。host=claudecodeweb は tmux から claude --cloud を、host=codexcloud は codex exec --cloud (--env) を実行する。どちらも依頼文に board のスレッドを埋め込み、ワーカーの最終回答とパッチを agent-board-server が board の返信に中継し、その最後の行で完了、確認待ち、失敗にする。
  # tailnet への公開は board のホストで一度 `tailscale serve --bg 4100` を実行する (tailscaled が設定を保持する)
  config.systemd.user.services = lib.mkIf pkgs.stdenv.hostPlatform.isLinux (
    lib.optionalAttrs (serveOn != null) {
      agent-board = {
        Unit = {
          Description = "Vercel Board (vb serve, Tailscale Serve :443)";
          After = [ "network-online.target" ];
        };
        Service = {
          ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p %h/.local/share/agent-board";
          WorkingDirectory = "%h/.local/share/agent-board";
          ExecStart = "${vb}/bin/vb serve --port 4100 --dir %h/.local/share/agent-board/.board --no-open --tailscale ${serveOn}";
          Environment = [
            "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin"
          ];
          Restart = "on-failure";
          RestartSec = 5;
        };
        Install.WantedBy = [ "default.target" ];
      };
      # board の管理者。全ホストのタスクの着手と完了、返信の受け渡し、通知を 1 つのプロセスで受け持ち、
      # ほかのホストのエージェントは T3 Code の linked environment と bb の machine で動かす
      agent-board-server = {
        Unit = {
          Description = "Vercel Board server: run the work/ tasks of every host, hand replies to their threads and tell their creators";
          After = [
            "network-online.target"
            "agent-board.service"
          ];
          StartLimitIntervalSec = 0;
        };
        Service = {
          ExecStart = "${server}/bin/agent-board-server";
          Environment = environment;
          Restart = "always";
          RestartSec = 10;
          KillMode = "mixed";
          TimeoutStopSec = 300;
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
  );
}
