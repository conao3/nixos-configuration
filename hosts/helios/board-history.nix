{
  pkgs,
  ...
}:
let
  boardGistId = "b301f3d44372d4977df4b1df2849377c";
in
{
  systemd.user.services.board-history-update = {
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
          ${pkgs.curl}/bin/curl -fsSL "https://gist.githubusercontent.com/conao3/${boardGistId}/raw/board-history.json" \
            | ${pkgs.jq}/bin/jq -c '{points: [.history[] | {at, o, b, r}]}' > "$state" \
            || echo '{"points":[]}' > "$state"
        fi

        now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
        history=$(${pkgs.jq}/bin/jq -c --arg at "$now" --argjson o "$open" --argjson b "$blocked" --argjson r "$running" \
          '.points = ((.points + [{at: $at, o: $o, b: $b, r: $r}]) | .[-1344:])' "$state") || exit 1
        echo "$history" > "$state"

        ${pkgs.jq}/bin/jq -cnj --arg now "$now" --argjson o "$open" --argjson b "$blocked" --argjson r "$running" --slurpfile state "$state" \
          '{updated_at: $now, open: $o, blocked: $b, running: $r, history: $state[0].points}' \
          | ${pkgs.jq}/bin/jq -Rs '{files: {"board-history.json": {content: .}}}' \
          | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${boardGistId}" --input - >/dev/null
      ''}";
    };
  };

  systemd.user.timers.board-history-update = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*:1/15:20";
      AccuracySec = "5s";
      Persistent = true;
    };
  };
}
