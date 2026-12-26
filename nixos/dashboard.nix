{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.dashboard;
  frontend = pkgs.callPackage ../pkgs/dashboard/frontend.nix { };
  backendScript = pkgs.writeText "dashboard-backend.py" (
    builtins.readFile ../pkgs/dashboard/backend.py
  );
in
{
  options.services.dashboard = {
    enable = lib.mkEnableOption "localhost-only dashboard for listening ports";

    port = lib.mkOption {
      type = lib.types.port;
      default = 9500;
      description = "Port on 127.0.0.1 for serving the generated portal.";
    };

    bindAddress = lib.mkOption {
      type = lib.types.str;
      default = "127.0.0.1";
      description = "Address for nginx to bind.";
    };

    backendPort = lib.mkOption {
      type = lib.types.port;
      default = 9401;
      description = "Port on localhost for backend API.";
    };

    extraCatalog = lib.mkOption {
      type = lib.types.listOf (lib.types.attrsOf lib.types.anything);
      default = [ ];
      example = [
        {
          id = "ollama-remote";
          port = "11434";
          name = "Ollama on another host";
          group = "external";
          state = "external";
          purpose = "Remote Ollama API.";
          source = "hosts/example/default.nix";
          access = "http://ollama.example:11434";
          matchCurrentHost = false;
        }
      ];
      description = "Port catalog entries of the portal. An entry replaces the built-in one with the same id.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.nginx = {
      enable = true;
      virtualHosts."dashboard.local" = {
        listen = [
          {
            addr = cfg.bindAddress;
            port = cfg.port;
          }
        ];
        root = frontend;
        locations."/" = {
          tryFiles = "$uri /index.html";
        };
        locations."= /catalog.json" = {
          alias = pkgs.writeText "dashboard-catalog.json" (builtins.toJSON cfg.extraCatalog);
          extraConfig = ''
            add_header Cache-Control "no-store";
          '';
        };
        locations."/data/" = {
          proxyPass = "http://127.0.0.1:${toString cfg.backendPort}/data/";
          extraConfig = ''
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            add_header Cache-Control "no-store";
          '';
        };
        locations."/api/" = {
          proxyPass = "http://127.0.0.1:${toString cfg.backendPort}/";
          extraConfig = ''
            proxy_http_version 1.1;
            proxy_set_header Host $host;
          '';
        };
      };
    };

    systemd.services.dashboard-backend = {
      description = "Dashboard backend API";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      path = with pkgs; [
        iproute2
        procps
      ];
      serviceConfig = {
        ExecStart = "${pkgs.python3}/bin/python3 ${backendScript}";
        Restart = "always";
        RestartSec = "2";
        Environment = [
          "DASHBOARD_BACKEND_HOST=127.0.0.1"
          "DASHBOARD_BACKEND_PORT=${toString cfg.backendPort}"
        ];
      };
    };
  };
}
