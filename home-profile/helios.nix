{
  user = "conao";
  modules =
    import ./full.nix
    ++ import ./full-gui.nix
    ++ [
      (import ../home-manager/features/sanimmerse-agent.nix { anki = false; })
      (import ../home-manager/features/sellaite-dashboard.nix { host = "helios"; })
      ../home-manager/features/deepseek-harness.nix
      ../home-manager/features/mcp-bridges.nix
      ../home-manager/features/t3code-server.nix
      ../home-manager/features/gh-lookout.nix
      (import ../home-manager/features/agent-board.nix {
        host = "helios";
        boardUrl = "http://127.0.0.1:4100/api/board";
        serveOn = "conao-nixos-helios.tail6dd115.ts.net";
        hosts = [
          "helios"
          "eos"
        ];
        slots = {
          helios = 2;
          eos = 5;
          claudecodeweb = 20;
          codexcloud = 10;
        };
      })
    ];
}
