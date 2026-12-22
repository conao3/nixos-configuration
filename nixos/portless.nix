{
  pkgs,
  ...
}:
let
  portlessPackage = pkgs.callPackage ../pkgs/portless.nix { };

  # [REDACTED-CLIENT] の開発環境 (k3s) の traefik の web NodePort。Service を作り直して番号が変わったら合わせる:
  # kubectl -n traefik get svc traefik -o jsonpath='{.spec.ports[?(@.name=="web")].nodePort}'
  [REDACTED-CLIENT]TraefikWebPort = 30868;

  localhostListen = [
    {
      addr = "127.0.0.1";
      port = 80;
    }
    {
      addr = "[::1]";
      port = 80;
    }
  ];
in
{
  # 80 番は portless ではなく nginx が受ける。[REDACTED-CLIENT] はリポジトリの手順どおり http のまま traefik へ渡し
  # (https にすると React Router の CSRF 検査や OIDC の http の redirect_uri と合わない)、
  # それ以外のホストは portless の https へリダイレクトする。
  services.nginx = {
    enable = true;
    virtualHosts."localhost-https-redirect" = {
      default = true;
      serverName = "_";
      listen = localhostListen;
      locations."/".return = "302 https://$host$request_uri";
    };
    virtualHosts."[REDACTED-CLIENT].localhost" = {
      serverAliases = [ "*.[REDACTED-CLIENT].localhost" ];
      listen = localhostListen;
      locations."/" = {
        proxyPass = "http://127.0.0.1:${toString [REDACTED-CLIENT]TraefikWebPort}";
        proxyWebsockets = true;
        extraConfig = ''
          proxy_set_header Host $host;
          proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
          proxy_set_header X-Forwarded-Proto $scheme;
          proxy_buffering off;
          proxy_read_timeout 1h;
          client_max_body_size 0;
        '';
      };
    };
  };

  [REDACTED-SECRET-TOOL].secrets.portless-ca-key = {
    owner = "conao";
    group = "users";
    mode = "0600";
    path = "/home/conao/.portless/ca-key.pem";
  };

  security.pki.certificateFiles = [ ../[REDACTED-SECRETS]/portless-ca.crt ];

  system.activationScripts.portless-state = ''
    mkdir -p /home/conao/.portless
    chown conao:users /home/conao/.portless
    chmod 755 /home/conao/.portless
    cp -f ${../[REDACTED-SECRETS]/portless-ca.crt} /home/conao/.portless/ca.pem
    chown conao:users /home/conao/.portless/ca.pem
    chmod 644 /home/conao/.portless/ca.pem
    ${pkgs.findutils}/bin/find /home/conao/.portless -mindepth 1 ! -name 'ca-key.pem' -exec chown conao:users {} +
  '';

  systemd.services.portless-proxy = {
    description = "Portless HTTPS proxy (port 443)";
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    environment = {
      PORTLESS_STATE_DIR = "/home/conao/.portless";
      PORTLESS_WILDCARD = "1";
    };
    serviceConfig = {
      Type = "simple";
      User = "conao";
      Group = "users";
      AmbientCapabilities = [ "CAP_NET_BIND_SERVICE" ];
      CapabilityBoundingSet = [ "CAP_NET_BIND_SERVICE" ];
      ExecStart = "${portlessPackage}/bin/portless proxy start --foreground --port 443 --https --skip-trust";
      Restart = "always";
      RestartSec = 3;
      # portless は https で 443 番に立てると 80 番にもリダイレクトを立てる。80 番は nginx に任せるため bind を拒否する
      # (portless は 80 番の bind に失敗してもリダイレクトだけを諦めて動き続ける)。
      SocketBindDeny = [
        "ipv4:tcp:80"
        "ipv6:tcp:80"
      ];
    };
  };
}
