# Linux Home profile

The signed `home` profile covers `conao` on `conao-nixos-helios` and
`conao-nixos-eos` (x86_64-linux, shared Nix daemon). Static files deployed by
vug live under `vug/files/` mirroring their `$HOME`-relative target paths (and
are referenced from the macOS Home Manager modules to avoid duplication); only
`secrets/dev-rootCA.pem` remains in `secrets/` because `nixos/secrets.nix`
shares it. The Home package
revision `6438090` is the one required by the Brave registry record.
The NixOS flake has its own nixpkgs pin. The vug CLI comes from the flake,
and its exact store output and derivation are recorded as the lock runtime.

Use `make vug-lock VUG_HOST=conao-nixos-helios` and
`make vug-lock VUG_HOST=conao-nixos-eos` to regenerate both locks from a
clean matching `../vug-packages` checkout. The targets default to the local
user and the key and trust file under `${XDG_CONFIG_HOME:-~/.config}/vug`.
The package roots are signed by `cache.nixos.org-1` (nixpkgs) and
`vug-cache-1` (Brave). The vug runtime is the local-build root.

## Activation and rollback

1. On each host, ensure the user manager has lingering enabled and
   `trust.toml` trusts both caches and the lock signing key.
   `make vug-plan` can report Home Manager ownership until handoff.
2. For daily Home-only updates (packages and `vug/files/`), run `make vug-switch`
   (no sudo, no flake evaluation). For combined OS + Home updates, run
   `make switch`: it builds the NixOS toplevel and passes `--os-candidate` to
   `vug switch`, which skips OS switching (zero sudo) when `/run/current-system`
   already matches and runs `observe-os` protected checks plus OS switch before
   Home when the OS changed. Pass `VUG_SWITCH_FLAGS="--allow-protected UNIT"`
   when approving a protected unit restart.
   Preserve any `.backup` siblings of vug-managed files at another
   location because vug refuses to replace paths with a backup sibling.
   On helios, check the MIME list, XFCE helpers, and both Fcitx targets.
3. Before changing a vug generation, record its number with
   `vug home status --profile home`. To restore it, plan with
   `vug home rollback --file vug.star --lock "vug/locks/$(hostname -s).lock" --generation N > rollback.json`
   and apply with `vug home apply --plan rollback.json --wait`.
   To return ownership to Home Manager after the first vug activation,
   apply a signed declaration for the same host and profile with empty
   package, file, and desktop-entry sets. Once vug has released those links,
   switch to the previous NixOS configuration. If vug never applied,
   the previous configuration can be switched back directly.

## Migration ledger

Ownership is for helios and eos. The macOS profile imports
`home-profile/vug-migrated.nix` for its original dotfiles, Worktrunk, and
Zellij. The ledger covers the 38 feature modules under
`home-manager/features/`.

| Module | Owner | Scope or remaining blocker |
| --- | --- | --- |
| agent-board | home-manager | Host-specific user services and local package |
| atuin | home-manager | Shell integration |
| bash | home-manager | Login and interactive shell initialization |
| battery-warning | home-manager | User timer and local warning script |
| bb-desktop | home-manager | Activation and ACP provider configuration |
| birdclaw | home-manager | Local package and application settings |
| cherry-studio | home-manager | Local provider helpers. vug owns the MIME association |
| claude | home-manager | nix-agents, activation, and integrations |
| codex-desktop | home-manager | Custom flake input and hooks |
| demo-mode | home-manager | Session-specific scripts and host integration |
| dev-ca | vug | Static root CA certificate |
| direnv | home-manager | Shell integration |
| dotfiles | vug | Clojure, cljgen, nREPL, and Fcitx files |
| emacs | home-manager | Package overlay and editor activation |
| gh-lookout | home-manager | Custom flake input (gh CLI extension) |
| git | home-manager | Git hooks, settings, and activation |
| internal-panel-120hz | home-manager | XFCE session autostart |
| mise | home-manager | Shell integration and tool settings |
| mpv | home-manager | Player settings |
| neovim | home-manager | Plugin configuration and generated editor package |
| nom | home-manager | Shell integration |
| onepassword | home-manager | Desktop autostart and native messaging |
| overhear | home-manager | Custom flake input and Ollama service |
| programs-enable | home-manager | vug supplies the listed standalone programs. Home Manager retains other programs, shell integration, and Vim's plugin |
| pure | home-manager | Shell prompt integration |
| sanimmerse-agent | home-manager | Host-specific integration and service |
| sellaite-chrome-desktop | home-manager | Browser profile and local wrapper |
| sellaite-dashboard | home-manager | Host-specific configuration and service |
| t3code-server | home-manager | Active user service and custom package |
| t3code | home-manager | Settings merge activation and custom packages |
| tigervnc | vug | Viewer defaults. Home Manager still supplies the viewer |
| voice-type | home-manager | User service and hotkeys |
| wezterm | home-manager | Terminal configuration |
| worktrunk | vug | Package and config. Home Manager initializes the shell integration |
| xdg | vug | XFCE helpers and MIME defaults |
| xfce | home-manager | xfconf settings and session integration |
| zellij | vug | Package, configuration, and Sando layout |
| zsh | home-manager | Login and interactive shell initialization |

The 33 nixpkgs packages are listed in [packages.star](packages.star).
Vim uses `vim-full` and its `xxd` output. Home Manager still supplies
Alacritty's terminfo and Vim's `vim-sensible` plugin. The legacy Brave
package recipe stays in `pkgs/brave/` and the profile uses the signed
`vug-packages` recipe.
