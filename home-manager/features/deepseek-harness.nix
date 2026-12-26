{
  config,
  inputs,
  lib,
  pkgs,
  system,
  ...
}:
let
  dsh = inputs.llm-agents.packages.${system}.dsh.override { nodejs = pkgs.nodejs_24; };

  cfg = config.conao3.deepseekHarness;

  tailscaleAuthPlugin = pkgs.writeText "dsh-tailscale-auth.mjs" ''
    export const name = "tailscale-auth";
    export const inject = ["connection", "connection.authentication"];

    function header(headers, key) {
      if (headers instanceof Headers) return headers.get(key) ?? undefined;
      const value = headers?.[key];
      return typeof value === "string" ? value : undefined;
    }

    export function apply(ctx, config = {}) {
      const allowed = new Set(Array.isArray(config.allowedLogins) ? config.allowedLogins : []);
      const peer = ctx.connection.createPeer({ principal: { kind: "owner" } });
      ctx.connection.authentication.register({
        authenticate(request) {
          const login = header(request.headers, "tailscale-user-login");
          return login !== undefined && allowed.has(login) ? peer : undefined;
        },
      });
    }
  '';

  tailscaleAuthPatch = pkgs.writeText "deepseek-harness-tailscale-auth.patch.yml" ''
    - insert:
        - id: tailscale-auth
          name: ${tailscaleAuthPlugin}
          config:
            allowedLogins:
              - ${cfg.allowedLogin}
  '';

  seedPatch = pkgs.writeText "deepseek-harness-web-cordis.patch.yml" ''
    - id: llm-pi-ai
      config:
        providers:
          boundless:
            displayName: Boundless
            apiKeyEnv: BOUNDLESS_API_KEY
            api: openai-completions
            baseURL: https://api.inference.boundless.network/v1
            models:
              - id: deepseek/deepseek-v4.1-flash-1214
                name: DeepSeek V4.1 Flash 1214
                input: [text, image]
              - id: deepseek/deepseek-v4.1-flash-1017
                name: DeepSeek V4.1 Flash 1017
                input: [text, image]
              - id: moonshotai/kimi-k3.1-pro
                name: Kimi K3.1 Pro
                input: [text, image]
              - id: z-ai/glm-5.3
                name: GLM-5.3
                input: [text]
              - id: z-ai/glm-5.3-flash
                name: GLM-5.3 Flash
                input: [text, image]
              - id: amazon/ergo
                name: Amazon Ergo
                input: [text]
              - id: xiaomi/mimo-v2.6-flash
                name: MiMo-V2.6 Flash
                input: [text, image]
              - id: qwen/qwen4-35b-a3b
                name: Qwen4-35B-A3B
                input: [text, image]
              - id: thinkingmachines/inkling-2-mini
                name: Inkling 2 Mini
                input: [text, image]
    - id: agent-default-model
      config:
        provider: boundless
        model: deepseek/deepseek-v4.1-flash-1214
  '';

  service = pkgs.writeShellScript "deepseek-harness" ''
    set -euo pipefail
    export BOUNDLESS_API_KEY="$(< "${cfg.keyFile}")"
    exec ${lib.getExe dsh} --profile web \
      --patch ${tailscaleAuthPatch} \
      --host 127.0.0.1 \
      --port 3080 \
      --no-open \
      --public-url https://${cfg.publicAuthority}/ \
      --trusted-host ${cfg.publicAuthority}
  '';

  runtimePath = lib.makeBinPath [
    pkgs.bashInteractive
    pkgs.bubblewrap
    pkgs.coreutils
    pkgs.git
    pkgs.nodejs_24
    pkgs.ripgrep
  ];
in
{
  options.conao3.deepseekHarness = {
    publicAuthority = lib.mkOption {
      type = lib.types.str;
      default = "localhost:3080";
      example = "host.example.ts.net:3080";
      description = "Host and port of the HTTPS URL that the browser opens.";
    };
    allowedLogin = lib.mkOption {
      type = lib.types.str;
      default = "nobody@example.com";
      description = "Tailscale login that owns the harness.";
    };
    keyFile = lib.mkOption {
      type = lib.types.str;
      default = "$HOME/.config/boundless/api.key";
      description = "File with the Boundless API key. The service shell expands $HOME.";
    };
  };

  config.home.packages = [ dsh ];

  # DeepSeek Harness Web UI。127.0.0.1:3080 で待ち、tailnet へは `tailscale serve --bg --https=3080 http://127.0.0.1:3080` を
  # 一度実行して出す。Tailscale Serve が付与する `Tailscale-User-Login` で自動認証するため、トークン URL なしでそのまま開ける
  config.home.activation.deepseekHarnessSeed = lib.mkIf pkgs.stdenv.hostPlatform.isLinux (
    lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      patch="$HOME/.dsh/profiles/web/cordis.patch.yml"
      $DRY_RUN_CMD ${pkgs.coreutils}/bin/mkdir -p "$(${pkgs.coreutils}/bin/dirname "$patch")"
      $DRY_RUN_CMD ${pkgs.coreutils}/bin/chmod 0700 "$HOME/.dsh"
      if [ ! -e "$patch" ] || ! ${pkgs.gnugrep}/bin/grep -qEv '^[[:space:]]*(#.*|\[\])?$' "$patch"; then
        $DRY_RUN_CMD ${pkgs.coreutils}/bin/install -m 0644 ${seedPatch} "$patch"
      fi
    ''
  );

  config.systemd.user.services.deepseek-harness = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
    Unit = {
      Description = "DeepSeek Harness Web UI (Tailscale Serve :3080)";
      After = [ "network-online.target" ];
    };
    Service = {
      ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p %h/.dsh/profiles/web";
      ExecStart = service;
      WorkingDirectory = "%h";
      Environment = [
        "DSH_HOME=%h/.dsh"
        "PATH=${runtimePath}:%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin"
      ];
      Restart = "on-failure";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };
}
