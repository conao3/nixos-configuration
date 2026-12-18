{
  user = "conao";
  modules =
    import ./full.nix
    ++ import ./full-gui.nix
    ++ [
      ../home-manager/features/battery-warning.nix
      ../home-manager/features/gh-lookout.nix
      ../home-manager/features/internal-panel-120hz.nix
      ../home-manager/features/demo-mode.nix
      (import ../home-manager/features/sanimmerse-agent.nix { anki = true; })
      (import ../home-manager/features/sellaite-dashboard.nix { host = "eos"; })
      ../home-manager/features/mcp-bridges.nix
      { xdg.configFile."cwire/muse/profile".text = "agent001"; }
      (import ../home-manager/features/agent-board.nix {
        host = "eos";
        boardUrl = "https://conao-nixos-helios.tail6dd115.ts.net/api/board";
      })
    ];
}
