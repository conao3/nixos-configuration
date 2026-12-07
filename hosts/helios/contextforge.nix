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
  };

  systemd.tmpfiles.rules = [
    "d /var/lib/contextforge 0750 10001 10001 -"
  ];

  virtualisation.oci-containers = {
    backend = "docker";
    containers.contextforge = {
      image = "ghcr.io/ibm/mcp-context-forge:v1.1.2";
      autoStart = true;
      extraOptions = [
        "--network=host"
      ];
      volumes = [
        "/var/lib/contextforge:/data"
      ];
      environment = {
        HOST = "127.0.0.1";
        PORT = "4444";
        DATABASE_URL = "sqlite:////data/mcp.db";
        GUNICORN_WORKERS = "1";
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
        INSECURE_ALLOW_QUERYPARAM_AUTH = "true";
        INSECURE_QUERYPARAM_AUTH_ALLOWED_HOSTS = ''["design.penpot.app"]'';
        OAUTH_TOKEN_REFRESH_THRESHOLD_SECONDS = "600";
        TOKEN_EXPIRY = "1440";
      };
      environmentFiles = [
        config.sops.templates."contextforge-env".path
      ];
    };
  };

  systemd.services.contextforge-cloudflared = {
    description = "Cloudflare Tunnel for IBM ContextForge (mcp.conao3.com)";
    after = [
      "network-online.target"
      "docker-contextforge.service"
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

  # ContextForge SSRF validator unconditionally blocks RFC 6598 (100.64.0.0/10)
  # even when listed in SSRF_ALLOWED_NETWORKS. Proxy eos Tailscale Serve bridges
  # through local nginx so ContextForge connects via 127.0.0.1 while keeping
  # SSRF protection enabled.
  services.nginx.virtualHosts =
    let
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
      "drawio-eos-mcp.local" = mkTailscaleMcpProxy 3743 "conao-nixos-eos.tail6dd115.ts.net" 3733;
      "sellaite-eos-mcp.local" = mkTailscaleMcpProxy 3744 "conao-nixos-eos.tail6dd115.ts.net" 3734;
      "t3code-helios-mcp.local" = mkTailscaleMcpProxy 3745 "conao-nixos-helios.tail6dd115.ts.net" 8443;
    };
}
