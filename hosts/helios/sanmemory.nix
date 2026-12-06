{
  config,
  inputs,
  pkgs,
  ...
}:
let
  sanmemoryPkg = inputs.sanmemory.packages.${pkgs.stdenv.hostPlatform.system}.default;
  configFile = pkgs.writeText "sanmemory-config.toml" ''
    [server]
    listen_local = "127.0.0.1:17810"
    listen_remote = "127.0.0.1:17811"
    allowed_hosts = [
      "127.0.0.1",
      "localhost",
      "conao-nixos-helios.tail6dd115.ts.net",
      "memory.sancode.dev",
    ]
    max_mcp_body_bytes = 4194304
    max_blob_bytes = 33554432
    write_rate_limit_per_min = 30
    decide_concurrency = 2

    [server.cf_access]
    team_domain = "https://sancodellc.cloudflareaccess.com"
    audience = "64f6b57857ff639ecf8b106f31654063e3feecf592487cadbe13d9f75c4469fa"

    [store]
    repo_dir = "/var/lib/sanmemory/repo"
    db_path = "/var/lib/sanmemory/index.sqlite"
    blob_dir = "/var/lib/sanmemory/blobs"
    audit_log_path = "/var/lib/sanmemory/audit.jsonl"
    mirror_dir = "/home/conao/memory"
    git_author_name = "sanmemory"
    git_author_email = "conao3@gmail.com"
    remote_name = "origin"
    branch = "master"
    auto_push = true
    max_memory_md_bytes = 10240

    [decision_rag]
    enabled = true
    api_url = "https://opencode.ai/zen/v1/chat/completions"
    api_key_env = "SANMEMORY_RAG_API_KEY"
    model = "big-pickle"
    timeout_secs = 30
    concurrency = 6

    [[tokens]]
    id = "local-full"
    scope_slug = "local-full"
    token_sha256 = "fcf3c38ccca0355ab02c3f1851532f8a19bf16f52e4314bd7420b6e194c08ba8" # gitleaks:allow
    allow_remote = false
    allow_personal = true
    allow_lint_ok = true
    allow_read = ["public/**", "clients/**", "personal/**", "inbox/**"]
    allow_write = ["public/**", "clients/**", "personal/**", "inbox/**"]
    deny = [".git/**", "personal/canada/archive/**/shifts*"]
    blob_quota_bytes = 2147483648

    [[tokens]]
    id = "sancode-products"
    scope_slug = "sancode-products"
    token_sha256 = "c9b0b7d1b62aeee161d2fc96ca497a758a0527af48b3f4d3caadc1855185493f" # gitleaks:allow
    allow_remote = true
    allow_personal = false
    allow_lint_ok = false
    allow_read = [
      "public/**",
      "clients/sancode/products/**",
      "inbox/sancode-products/**",
    ]
    allow_write = [
      "clients/sancode/products/**",
      "inbox/sancode-products/**",
    ]
    deny = [
      ".git/**",
      "personal/**",
      "clients/sancode/corp/**",
    ]
    blob_quota_bytes = 268435456

    [[tokens]]
    id = "public-ro"
    scope_slug = "public-ro"
    token_sha256 = "9af9889ff023db64088b8c8a8cea5018463c52fdfe311b2d3e4f4ca24780af76" # gitleaks:allow
    allow_remote = true
    allow_personal = false
    allow_lint_ok = false
    allow_read = ["public/**", "inbox/public-ro/**"]
    allow_write = ["inbox/public-ro/**"]
    deny = [".git/**", "clients/**", "personal/**"]
    blob_quota_bytes = 67108864
  '';
in
{
  sops.secrets.sanmemory-tunnel-token = {
    owner = "conao";
  };

  systemd.tmpfiles.rules = [
    "d /var/lib/sanmemory 0750 conao users -"
    "d /var/lib/sanmemory/blobs 0750 conao users -"
  ];

  systemd.services.sanmemory = {
    description = "sanmemory Memory MCP server";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    path = [
      pkgs.git
      pkgs.openssh
      "/etc/profiles/per-user/conao"
    ];
    serviceConfig = {
      Type = "simple";
      User = "conao";
      Group = "users";
      Environment = [
        "HOME=/home/conao"
        "RUST_LOG=info"
      ];
      ExecStart = "${sanmemoryPkg}/bin/sanmemory server start-server --config ${configFile}";
      Restart = "always";
      RestartSec = 5;
    };
  };

  systemd.services.sanmemory-cloudflared = {
    description = "Cloudflare Tunnel for sanmemory remote listener (memory.sancode.dev)";
    after = [
      "network-online.target"
      "sanmemory.service"
    ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      Type = "simple";
      User = "conao";
      Group = "users";
      ExecStart = "${pkgs.cloudflared}/bin/cloudflared tunnel --no-autoupdate run --token-file ${config.sops.secrets.sanmemory-tunnel-token.path}";
      Restart = "always";
      RestartSec = 5;
    };
  };
}
