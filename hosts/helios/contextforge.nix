{
  config,
  pkgs,
  ...
}:
{
  sops = {
    secrets = {
      contextforge-admin-password = { };
      contextforge-default-user-password = { };
      contextforge-jwt-secret = { };
      contextforge-auth-encryption-secret = { };
      contextforge-tunnel-token = {
        owner = "conao";
      };
      contextforge-saas-general-token = {
        owner = "conao";
        mode = "0400";
      };
    };

    templates."contextforge-env" = {
      mode = "0600";
      content = ''
        PLATFORM_ADMIN_PASSWORD=${config.sops.placeholder."contextforge-admin-password"}
        DEFAULT_USER_PASSWORD=${config.sops.placeholder."contextforge-default-user-password"}
        JWT_SECRET_KEY=${config.sops.placeholder."contextforge-jwt-secret"}
        AUTH_ENCRYPTION_SECRET=${config.sops.placeholder."contextforge-auth-encryption-secret"}
      '';
    };

    templates."contextforge-proxy-env" = {
      mode = "0600";
      content = ''
        CF_PROXY_ADMIN_PASSWORD=${config.sops.placeholder."contextforge-admin-password"}
      '';
    };
  };

  systemd.tmpfiles.rules = [
    "d /var/lib/contextforge 0750 10001 10001 -"
    "d /var/lib/contextforge-proxy 0750 conao users -"
    "d /var/backups/contextforge 0700 root root -"
  ];

  virtualisation.oci-containers = {
    backend = "docker";
    containers.contextforge = {
      image = "ghcr.io/ibm/mcp-context-forge:v1.1.2";
      autoStart = true;
      extraOptions = [
        "--network=host"
        "--memory=2g"
        "--memory-swap=2560m"
      ];
      volumes = [
        "/var/lib/contextforge:/data"
      ];
      environment = {
        HOST = "127.0.0.1";
        PORT = "4446";
        DATABASE_URL = "sqlite:////data/mcp.db";
        GUNICORN_WORKERS = "1";
        GUNICORN_MAX_REQUESTS = "1000";
        APP_DOMAIN = "https://mcp.conao3.com";
        ENVIRONMENT = "production";
        SECURE_COOKIES = "true";
        COOKIE_SAMESITE = "lax";
        AUTH_REQUIRED = "true";
        EMAIL_AUTH_ENABLED = "true";
        MCP_CLIENT_AUTH_ENABLED = "true";
        PLATFORM_ADMIN_EMAIL = "conao3@sancode.dev";
        PLATFORM_ADMIN_FULL_NAME = "Naoya Yamashita";
        JWT_AUDIENCE = "mcpgateway-api";
        JWT_ISSUER = "mcpgateway";
        MCPGATEWAY_UI_ENABLED = "true";
        MCPGATEWAY_ADMIN_API_ENABLED = "true";
        TRUSTED_PROXY_IPS = "127.0.0.1,::1";
        SSRF_PROTECTION_ENABLED = "true";
        SSRF_ALLOW_LOCALHOST = "true";
        SSRF_ALLOW_PRIVATE_NETWORKS = "false";
        SSRF_ALLOWED_NETWORKS = ''["100.64.0.0/10"]'';
        SSRF_BLOCKED_NETWORKS = ''["169.254.169.254/32","169.254.169.123/32","fd00::1/128","169.254.0.0/16","fe80::/10"]'';
        CACHE_TYPE = "memory";
        USE_STATEFUL_SESSIONS = "true";
        MCP_LIST_PAGE_SIZE = "1000";
        PAGINATION_DEFAULT_PAGE_SIZE = "500";
        OAUTH_TOKEN_REFRESH_THRESHOLD_SECONDS = "600";
        TOKEN_EXPIRY = "1440";
        RATE_LIMIT_MEDIUM_RPM = "600";
        RATE_LIMIT_LOCKOUT_THRESHOLD = "50";
        RATE_LIMIT_LOCKOUT_DURATION_MINUTES = "1";
        TOOL_TIMEOUT = "120";
        # A failed health check only marks a gateway offline (its tools then refuse calls) and a
        # passing one marks it back online; it cannot be turned off (0 checks without pause).
        HEALTH_CHECK_INTERVAL = "86400";
      };
      environmentFiles = [
        config.sops.templates."contextforge-env".path
      ];
    };
  };

  systemd.services.contextforge-proxy = {
    description = "Progressive-disclosure MCP + OAuth 2.1/DCR proxy for ContextForge";
    after = [
      "network-online.target"
      "docker-contextforge.service"
    ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      CF_PROXY_HOST = "127.0.0.1";
      CF_PROXY_PORT = "4445";
      CF_PROXY_PUBLIC_URL = "https://mcp.conao3.com";
      CF_PROXY_UPSTREAM_URL = "http://127.0.0.1:4446";
      CF_PROXY_DB_PATH = "/var/lib/contextforge-proxy/oauth.db";
      CF_PROXY_GENERAL_TOKEN_FILE = config.sops.secrets.contextforge-saas-general-token.path;
      CF_PROXY_FULL_TOKEN_FILE = "/home/conao/.config/contextforge/full-token";
      CF_PROXY_GENERAL_SERVER_ID = "538486d28d054fc08c9cd23374f8e8db";
      CF_PROXY_FULL_SERVER_ID = "360a1ac9a777476bbdd33af4835446fe";
    };
    serviceConfig = {
      Type = "simple";
      User = "conao";
      Group = "users";
      EnvironmentFile = config.sops.templates."contextforge-proxy-env".path;
      ExecStart = "${pkgs.python3}/bin/python3 ${../../pkgs/contextforge-proxy.py}";
      Restart = "always";
      RestartSec = 3;
    };
  };

  systemd.services.contextforge-backup = {
    description = "Daily online SQLite backup for ContextForge and contextforge-proxy";
    serviceConfig = {
      Type = "oneshot";
      UMask = "0077";
      ExecStart = pkgs.writeShellScript "contextforge-backup" ''
        set -euo pipefail
        dir="/var/backups/contextforge"
        ts="$(${pkgs.coreutils}/bin/date +%Y%m%d-%H%M%S)"
        ${pkgs.coreutils}/bin/mkdir -p "$dir"

        backup_db() {
          local src="$1"
          local prefix="$2"
          if [ -f "$src" ]; then
            local dst="$dir/''${prefix}-''${ts}.db"
            ${pkgs.sqlite}/bin/sqlite3 "$src" ".timeout 10000" ".backup '$dst'"
            local chk
            chk="$(${pkgs.sqlite}/bin/sqlite3 "$dst" "PRAGMA quick_check;")"
            if [ "$chk" != "ok" ]; then
              echo "integrity check failed for $dst: $chk" >&2
              ${pkgs.coreutils}/bin/rm -f "$dst"
              exit 1
            fi
          fi
        }

        backup_db "/var/lib/contextforge/mcp.db" "mcp"
        backup_db "/var/lib/contextforge-proxy/oauth.db" "oauth"

        # Retain the latest 14 days of backups
        ${pkgs.findutils}/bin/find "$dir" -maxdepth 1 -type f -name '*.db' -mtime +14 -delete
      '';
    };
  };

  systemd.timers.contextforge-backup = {
    description = "Run daily SQLite backup for ContextForge and contextforge-proxy";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 03:30:00";
      RandomizedDelaySec = "15m";
      Persistent = true;
    };
  };

  systemd.services.contextforge-cloudflared = {
    description = "Cloudflare Tunnel for IBM ContextForge (mcp.conao3.com)";
    after = [
      "network-online.target"
      "nginx.service"
      "docker-contextforge.service"
      "contextforge-proxy.service"
    ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      Type = "simple";
      User = "conao";
      Group = "users";
      ExecStart = "${pkgs.cloudflared}/bin/cloudflared tunnel --no-autoupdate run --token-file ${config.sops.secrets.contextforge-tunnel-token.path}";
      Restart = "always";
      RestartSec = 5;
    };
  };

  # 1) Unified front router on 127.0.0.1:4444 (Cloudflare Tunnel target for mcp.conao3.com):
  #    routes progressive MCP (/p/*) and inbound OAuth 2.1 + DCR (/.well-known/oauth-*, /mcp-oauth/*)
  #    to contextforge-proxy (:4445) and everything else to ContextForge (:4446).
  # 2) Tailscale Serve proxies for ContextForge upstream gateways so ContextForge connects via
  #    127.0.0.1 while keeping SSRF_PROTECTION_ENABLED=true (RFC 6598 100.64.0.0/10 is blocked).
  services.nginx.virtualHosts =
    let
      proxyHeaders = ''
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_read_timeout 3600s;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
      '';
      mkProxyLoc = port: {
        proxyPass = "http://127.0.0.1:${toString port}";
        extraConfig = proxyHeaders;
      };
      mkTailscaleMcpProxy = localPort: remoteHost: remotePort: {
        listen = [
          {
            addr = "127.0.0.1";
            port = localPort;
          }
        ];
        locations."/" = {
          proxyPass = "https://${remoteHost}:${toString remotePort}";
          extraConfig = ''
            proxy_ssl_server_name on;
            proxy_http_version 1.1;
            proxy_buffering off;
            proxy_read_timeout 3600s;
            proxy_set_header Connection "";
          '';
        };
      };
    in
    {
      "contextforge-front.local" = {
        listen = [
          {
            addr = "127.0.0.1";
            port = 4444;
          }
        ];
        locations = {
          "^~ /.well-known/oauth-protected-resource" = mkProxyLoc 4445;
          "^~ /.well-known/oauth-authorization-server" = mkProxyLoc 4445;
          "^~ /.well-known/openid-configuration" = mkProxyLoc 4445;
          "^~ /mcp-oauth/" = mkProxyLoc 4445;
          "^~ /p/" = mkProxyLoc 4445;
          "/" = mkProxyLoc 4446;
        };
      };
      "sellaite-eos-mcp.local" = mkTailscaleMcpProxy 3744 "conao-nixos-eos.tail6dd115.ts.net" 3734;
      "t3code-helios-mcp.local" = mkTailscaleMcpProxy 3745 "conao-nixos-helios.tail6dd115.ts.net" 8443;
      "shell-eos-mcp.local" = mkTailscaleMcpProxy 3746 "conao-nixos-eos.tail6dd115.ts.net" 3735;
    };
}
