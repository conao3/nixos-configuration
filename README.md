<p align="center"><img src="docs/assets/banner.png" alt="nixos-configuration: Declarative NixOS and macOS setup with Nix flakes and home-manager" width="880"></p>

<p align="center"><strong>Declarative NixOS and macOS setup with Nix flakes and home-manager</strong></p>

<p align="center"><a href="https://github.com/conao3/nixos-configuration/actions/workflows/ci.yml"><img src="https://github.com/conao3/nixos-configuration/actions/workflows/ci.yml/badge.svg?branch=master" alt="CI"></a> <a href="https://github.com/conao3/nixos-configuration/stargazers"><img src="https://img.shields.io/github/stars/conao3/nixos-configuration?style=flat" alt="GitHub stars"></a></p>

<p align="center"><a href="#usage">Usage</a> | <a href="#maintenance">Maintenance</a> | <a href="#license">License</a></p>

<h1>nixos-configuration</h1>

Personal Nix configuration for NixOS and macOS systems using Nix flakes, nix-darwin, and home-manager.

## Overview

This repository contains declarative system configurations for:

- **NixOS** - Full system configuration for Linux machines
- **macOS** - System configuration via nix-darwin
- **home-manager** - User environment and dotfiles management

The flake exports the modules and the functions that assemble a machine. The machines
themselves, with their hardware, accounts, and secrets, live in a separate flake that
takes this one as an input. The two configurations here are samples:

- `conao-nixos-example` imports every shared module without private settings. CI and
  `make lint` evaluate it.
- `conao-nixos-minimal` is a small VM (`make vm-minimal`).

## Repository Structure

```
.
├── flake.nix          # Main flake entry point
├── lib/               # mkNixosSystem, mkDarwinSystem, assertMatchingNixpkgs, homeProfiles
├── modules/           # nixosModules, darwinModules, and homeModules of the flake
├── flake/             # flake-parts modules (treefmt, etc.)
├── common/            # Modules shared between NixOS and nix-darwin
├── darwin/            # macOS (nix-darwin) configuration
├── nixos/             # NixOS-specific modules
├── hosts/             # Modules of single machines, and the sample hosts
├── home-manager/      # home-manager modules
│   ├── base.nix       # username, stateVersion, sessionPath
│   ├── pkgs.nix       # user package list
│   └── features/      # one module per feature (emacs, neovim, git, zsh, etc.)
├── home-profile/      # lists of feature modules
├── pkgs/              # custom package definitions
└── overlays/          # Nix package overlays
```

## Prerequisites

- [Nix](https://nixos.org/download.html) with flakes enabled
- For macOS: [nix-darwin](https://github.com/LnL7/nix-darwin)

## Usage

Assemble a machine in your own flake:

```nix
{
  inputs.nixos-configuration.url = "github:conao3/nixos-configuration";
  inputs.nixpkgs.follows = "nixos-configuration/nixpkgs";

  outputs =
    { nixos-configuration, ... }@inputs:
    let
      inherit (nixos-configuration) homeModules lib nixosModules;
    in
    assert lib.assertMatchingNixpkgs inputs;
    {
      nixosConfigurations.my-host = lib.mkNixosSystem {
        homeProfile = {
          user = "conao";
          modules = lib.homeProfiles.full ++ [ homeModules.mcp-bridges ];
        };
        modules = [
          nixosModules.sunshine
          ./hosts/my-host
        ];
        # Reaches the NixOS and the home-manager modules.
        specialArgs.privateInputs = inputs;
      };
    };
}
```

The modules take personal settings through options under `conao3.*`, for example
`conao3.t3code.providerInstances`, `conao3.agentBoard.boardUrl`, and
`conao3.llmUsageDashboard.settings`. `services.portless.caCertificate` and
`services.dashboard.extraCatalog` work the same way. Every option has a default that
evaluates, and `programs.agents.instructions` replaces the short default `AGENTS.md`.

Some commands run from the checkout at `~/ghq/github.com/conao3/nixos-configuration`,
so that an edit works without a rebuild. They read these files:

| File | Content |
|---|---|
| `~/.config/pick-model/model-routes.toml` | Route table. Start from `pkgs/pick-model/model-routes.example.toml`. |
| `~/.config/pick-model/prompt.toml` | Personal lines of `pick-model prompt` (optional) |
| `~/.config/t3-rule-sync/env` | `T3_RULE_SYNC_*` variables (optional) |
| `~/.config/ai-gateway/key` | Key of `t3-media` (or `AI_GATEWAY_API_KEY`) |

To try a local change of this repository from the other flake before you push it, add
`--override-input nixos-configuration git+file://$HOME/ghq/github.com/conao3/nixos-configuration`.
It includes uncommitted changes of tracked files.

### Local checks

`make test` runs the offline Python suites in `pkgs/tests/`, as in GitHub Actions.
Use Python 3.11 or newer, Bash, Git, and `jq`. The suites use local fixtures and,
where needed, loopback servers. The separate `ghq-sync.py` integration test needs a
built `ghq-sync` executable: pass its path to `python3 pkgs/tests/ghq-sync.py`.

`make test-usage` runs the tests of the usage dashboard (`hosts/helios/usage/`) and
also needs Node.js.

`nix fmt -- --fail-on-change .` checks formatting. `make lint` evaluates the sample
hosts and fails on evaluation errors or evaluation warnings. Both Nix checks use the
locked flake inputs and need access to those inputs or a populated Nix cache.

### Monitor a T3 Code thread

With `homeModules.t3code-server`, run these commands as the user running the
T3 Code server:

```sh
t3 thread list --project /path/to/project
t3-thread-monitor <thread-id>
```

The monitor prints the initial status and changes to the latest run's status or
pending request count. It does not print conversation text or modify the thread.
It exits successfully on completion and nonzero on failure, interruption,
cancellation, rollback, or a read error. Use
`timeout 30m t3-thread-monitor --interval 15 <thread-id>` to bound the wait; stopping
the monitor does not stop the thread.

### Show the effective model and effort of an agent session

`agent-effective` (all hosts) prints, for one session, three layers side by side
with the file or record that set each value:

- `config`: the provider's config files (Codex `config.toml` user, trusted
  project `.codex/config.toml` up to the git root, and `-p` profile layers;
  Claude `settings.json`). Codex 0.177.1 loads user settings, the selected profile, then trusted
  project settings from the repository root toward the working directory.
- `requested`: the model and effort T3 Code sent for the thread's latest run.
- `applied`: what the provider recorded for the turn (Codex rollout
  `turn_context`; Claude transcript model, and effort only for the calling
  session via `CLAUDE_EFFORT`).

It also prints the cwd (from the provider's turn record, else the thread's
worktree, else a non-shared provider session), Codex project trust, and each MCP server with the file
that defines it, the ContextForge profile, and the token scope (`full` /
`general`, matched against `~/.config/contextforge/*-token` and the directories in
`conao3.agentEffective.tokenDirs`).
Values it cannot read are shown as `未確認`. It never prints tokens, headers,
or environment values.

```sh
agent-effective                       # current T3 Code thread ($T3CODE_THREAD_ID)
agent-effective thread <thread-id>    # another thread on this host
agent-effective codex --home ~/.agents/.codex.conao3 --cwd ~/agent-hub -p fugu \
  --session <codex-session-id>        # --session fills the applied row
agent-effective --json thread <thread-id>
```

## Maintenance

### Update flake inputs aligned with binary cache

To avoid long build times, update nixpkgs to match the revision used by numtide's binary cache:

```sh
make update
```

This ensures that packages will be fetched from cache instead of being built locally.

Binary caches configured in `nixos/configuration.nix`:
- `https://nix-community.cachix.org` - Nix community packages
- `https://emacs-ci.cachix.org` - Multiple Emacs versions
- `https://cache.numtide.com` - llm-agents.nix packages

## License

MIT
