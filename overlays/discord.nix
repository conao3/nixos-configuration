# Workaround for nixpkgs#587050 (fixed upstream in nixpkgs#596428):
# Discord 1.0.171 dropped the legacy module updater, so build_info.json must set
# disableUpdater and localModulesRoot for local modules to resolve.
final: prev: {
  discord = prev.discord.override {
    unwrappedDiscord = prev.discord.unwrappedDiscord.overrideAttrs (old: {
      nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [ final.jq ];
      postInstall = (old.postInstall or "") + ''
        for app in $out/opt/*/; do
          jq --arg root "''${app}modules" '. + { disableUpdater: true, localModulesRoot: $root }' \
            "$app/resources/build_info.json" > build_info.json
          install -m444 build_info.json "$app/resources/build_info.json"
        done
      '';
    });
  };
}
