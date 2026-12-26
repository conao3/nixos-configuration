{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.conao3.boardHistory) gistId;
in
{
  options.conao3.boardHistory.gistId = lib.mkOption {
    type = lib.types.nullOr lib.types.str;
    default = null;
    description = "Gist that receives board-history.json. Null turns the job off.";
  };

  config.systemd.user.services.board-history-update = lib.mkIf (gistId != null) {
    description = "Publish Board task counts history to the widget Gist";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStart = "${pkgs.writeShellScript "board-history-update" ''
        set -u
        counts=$(${pkgs.python3}/bin/python3 ${./usage/board_tasks.py} waiting ready blocked claimed) || exit 1
        { read -r waiting && read -r ready && read -r blocked && read -r running; } <<< "$counts" || exit 1
        open=$((waiting + ready))

        state_dir="$HOME/.local/share/board-history"
        state="$state_dir/history.json"
        ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
        if [ ! -s "$state" ]; then
          # Seed from the Gist so the series continues seamlessly.
          ${pkgs.curl}/bin/curl -fsSL "https://gist.githubusercontent.com/conao3/${gistId}/raw/board-history.json" \
            | ${pkgs.jq}/bin/jq -c '{points: [.history[] | {at, o, b, r}]}' > "$state" \
            || echo '{"points":[]}' > "$state"
        fi

        now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
        ${pkgs.python3}/bin/python3 ${./usage/history.py} "$state" "$now" "$open" "$blocked" "$running" || exit 1

        ${pkgs.jq}/bin/jq -cnj --arg now "$now" --argjson o "$open" --argjson b "$blocked" --argjson r "$running" --slurpfile state "$state" \
          '{updated_at: $now, open: $o, blocked: $b, running: $r, history: $state[0].points}' \
          | ${pkgs.jq}/bin/jq -Rs '{files: {"board-history.json": {content: .}}}' \
          | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${gistId}" --input - >/dev/null
      ''}";
    };
  };

  config.systemd.user.timers.board-history-update = lib.mkIf (gistId != null) {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*:1/15:20";
      AccuracySec = "5s";
      Persistent = true;
    };
  };
}
