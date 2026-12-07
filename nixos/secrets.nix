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
        export PENPOT_MCP_KEY=${config.sops.placeholder."penpot-mcp-key"}
        export SAKANA_API_KEY=${config.sops.placeholder."sakana-api-key"}
        export SANMEMORY_SERVER=https://sanmemory.sancode.dev
        export SANMEMORY_TOKEN=${config.sops.placeholder."sanmemory-full-token"}
        export SANCHORIS_MCP_TOKEN=${config.sops.placeholder."sanchoris-mcp-token"}
        export SANCHORIS_DEV_MCP_TOKEN=${config.sops.placeholder."sanchoris-dev-mcp-token"}
      '';
    };
    templates."agy-mcp-config" = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/agy/mcp_config.json";
      content = builtins.toJSON {
        mcpServers = {
          sanmemory = {
            disabled = false;
            serverUrl = "https://sanmemory.sancode.dev/mcp";
            headers = {
              Authorization = "Bearer ${config.sops.placeholder."sanmemory-full-token"}";
            };
          };
          sanchoris = {
            disabled = false;
            serverUrl = "https://sanchoris.sancode.dev/mcp";
            headers = {
              Authorization = "Bearer ${config.sops.placeholder."sanchoris-mcp-token"}";
            };
          };
          sanchoris-dev = {
            disabled = false;
            serverUrl = "https://dev-sanchoris.sancode.dev/mcp";
            headers = {
              Authorization = "Bearer ${config.sops.placeholder."sanchoris-dev-mcp-token"}";
            };
          };
        };
      };
    };
    secrets.devin-api-key = {
      owner = "conao";
      path = "/home/conao/.config/devin-mcp/key";
    };
    secrets.n8n-api-key = { };
    secrets.cli-proxy-api-key = { };
    secrets.penpot-mcp-key = { };
    secrets.sakana-api-key = { };
    secrets.sanmemory-full-token = {
      owner = "conao";
      path = "/home/conao/.config/sanmemory/full-token";
    };
    secrets.sanmemory-general-token = {
      owner = "conao";
      path = "/home/conao/.config/sanmemory/general-token";
    };
    secrets.sanchoris-mcp-token = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/sanchoris/mcp-token";
    };
    secrets.sanchoris-dev-mcp-token = {
      owner = "conao";
      mode = "0600";
      path = "/home/conao/.config/sanchoris/dev-mcp-token";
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
