{
  config,
  ...
}:
{
  sops = {
    defaultSopsFile = ../secrets/secrets.yaml;
    age.keyFile = "/home/conao/.config/sops/age/keys.txt";
    templates."helios-env" = {
      owner = "conao";
      content = ''
        export DEVIN_API_KEY=${config.sops.placeholder."devin-api-key"}
        export N8N_API_KEY=${config.sops.placeholder."n8n-api-key"}
        export ANTHROPIC_WORKER_URL=https://cli-proxy-api.sancode.dev
        export ANTHROPIC_WORKER_API_TOKEN=${config.sops.placeholder."cli-proxy-api-key"}
        export SAKANA_API_KEY=${config.sops.placeholder."sakana-api-key"}
        export CONTEXTFORGE_GENERAL_TOKEN=${config.sops.placeholder."contextforge-general-token"}
        export CONTEXTFORGE_FULL_TOKEN=${config.sops.placeholder."contextforge-full-token"}
      '';
    };
    secrets.devin-api-key = { };
    secrets.n8n-api-key = { };
    secrets.cli-proxy-api-key = { };
    secrets.sakana-api-key = { };
    secrets.contextforge-general-token = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/contextforge/general-token";
    };
    secrets.contextforge-full-token = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/contextforge/full-token";
    };
    secrets.sanmemory-general-token = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/sanmemory/general-token";
    };
    secrets.sanmemory-full-token = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/sanmemory/full-token";
    };
    secrets.shell-mcp-token = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/contextforge/shell-mcp-token";
    };
    secrets.dev-ca-key = {
      owner = "conao";
      path = "/home/conao/.local/share/dev-ca/rootCA-key.pem";
    };
  };

  programs.zsh.interactiveShellInit = ''
    [ -f ${config.sops.templates."helios-env".path} ] && source ${
      config.sops.templates."helios-env".path
    }
  '';

  security.pki.certificateFiles = [
    ../secrets/dev-rootCA.pem
  ];
}
