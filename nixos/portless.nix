{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.portless;
  portlessPackage = pkgs.callPackage ../pkgs/portless.nix { };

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
  options.services.portless.caCertificate = lib.mkOption {
    type = lib.types.nullOr lib.types.path;
    default = null;
    description = ''
      CA certificate that the system trusts and portless signs with. The matching key belongs at
      /home/conao/.portless/ca-key.pem. Without a certificate, portless creates its own CA there.
    '';
  };

  # 80 番は portless ではなく nginx が受け、portless の https へリダイレクトする。
  # http のまま開発サーバーへ渡すホストは virtualHosts に足す。
  config.services.nginx = {
    enable = true;
    virtualHosts."localhost-https-redirect" = {
      default = true;
      serverName = "_";
      listen = localhostListen;
      locations."/".return = "302 https://$host$request_uri";
    };
  };

  config.security.pki.certificateFiles = lib.optional (cfg.caCertificate != null) cfg.caCertificate;

  config.system.activationScripts.portless-state = ''
    mkdir -p /home/conao/.portless
    chown conao:users /home/conao/.portless
    chmod 755 /home/conao/.portless
    ${lib.optionalString (cfg.caCertificate != null) ''
      cp -f ${cfg.caCertificate} /home/conao/.portless/ca.pem
      chown conao:users /home/conao/.portless/ca.pem
      chmod 644 /home/conao/.portless/ca.pem
    ''}
    ${pkgs.findutils}/bin/find /home/conao/.portless -mindepth 1 ! -name 'ca-key.pem' -exec chown conao:users {} +
  '';

  config.systemd.services.portless-proxy = {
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
