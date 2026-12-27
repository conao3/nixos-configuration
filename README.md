<p align="center"><img src="docs/assets/banner.png" alt="nixos-configuration: Declarative NixOS and macOS setup with Nix flakes and home-manager" width="880"></p>
<p align="center"><strong>Declarative NixOS and macOS setup with Nix flakes and home-manager</strong></p>
<p align="center"><a href="https://github.com/conao3/nixos-configuration/actions/workflows/ci.yml"><img src="https://github.com/conao3/nixos-configuration/actions/workflows/ci.yml/badge.svg?branch=master" alt="CI"></a> <a href="LICENSE"><img src="https://img.shields.io/github/license/conao3/nixos-configuration" alt="License: Apache-2.0"></a> <a href="https://github.com/conao3/nixos-configuration/stargazers"><img src="https://img.shields.io/github/stars/conao3/nixos-configuration?style=flat" alt="GitHub stars"></a></p>
<p align="center"><a href="#quick-start">Quick start</a> | <a href="#layout">Layout</a> | <a href="#checks">Checks</a> | <a href="#license">License</a></p>
<h1>nixos-configuration</h1>

Managing NixOS and macOS machines in one public repository gets messy when host secrets and machine-specific settings leak into shared modules. `nixos-configuration` separates reusable NixOS, nix-darwin, and home-manager modules into a public library flake while private host flakes supply machine values and secrets through `conao3.*` options. Two public sample hosts verify the full module tree and bootable VM image in CI.

## Quick start

Boot the minimal public sample host inside a QEMU VM:

```sh
make vm-minimal
```

Consume this flake from a private host flake using the exported helpers:

```nix
{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    nixos-configuration.url = "github:conao3/nixos-configuration";
  };

  outputs = { nixpkgs, nixos-configuration, ... }: {
    nixosConfigurations.my-host = nixos-configuration.lib.mkNixosSystem {
      inherit nixpkgs;
      system = "x86_64-linux";
      modules = [
        {
          conao3.user.name = "alice";
        }
      ];
    };
  };
}
```

Exported flake outputs:

- `nixosModules`, `darwinModules`, and `homeModules` for composable host configuration.
- `lib.mkNixosSystem` and `lib.mkDarwinSystem` for building NixOS and nix-darwin hosts.
- `lib.assertMatchingNixpkgs` to guard against nixpkgs input drift between flakes.
- `lib.homeProfiles.full` and `lib.homeProfiles.full-gui` for tiered home-manager environments.

## Layout

| Path | Purpose |
| --- | --- |
| `common/` | Cross-platform Nix settings shared by NixOS and macOS |
| `nixos/` | NixOS-specific system modules and services |
| `darwin/` | nix-darwin macOS modules and preferences |
| `home-manager/` | User-level CLI, editor, and GUI profiles |
| `hosts/` | Public sample hosts (`conao-nixos-example` and `conao-nixos-minimal`) |
| `modules/` | Reusable `conao3.*` option definitions |
| `pkgs/` | Custom package derivations |
| `overlays/` | Nixpkgs overlays applied across hosts |
| `lib/` | Flake builder helpers and profile aggregators |

Public sample hosts:

- `conao-nixos-example`: imports every shared module so `make lint` and CI catch broken options or evaluation errors across the tree.
- `conao-nixos-minimal`: lightweight NixOS configuration used to build and boot a test VM via `make vm-minimal`.

## Checks

Run static checks and test evaluations locally before pushing:

```sh
make lint
make test
```

## License

Licensed under the [Apache License 2.0](LICENSE).
