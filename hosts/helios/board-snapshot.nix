{
  pkgs,
  ...
}:
let
  boardSnapshotGistId = "cedc9977b5a7d9bde2bdbf34955b4d24";
  boardTasks = pkgs.lib.fileset.toSource {
    root = ./usage;
    fileset = ./usage/board_tasks.py;
  };
in
{
  systemd.user.services.board-snapshot-update = {
    description = "Publish Board snapshot to the dashboard Gist";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
      ExecStart = "${pkgs.writeShellScript "board-snapshot-update" ''
        set -eu -o pipefail
        tmp=$(${pkgs.coreutils}/bin/mktemp)
        trap '${pkgs.coreutils}/bin/rm -f "$tmp"' EXIT

        PYTHONPATH=${boardTasks} ${pkgs.python3}/bin/python3 ${./board-snapshot.py} > "$tmp"
        # Publish only a well-formed snapshot; a partial board read must
        # not overwrite the last good Gist content.
        ${pkgs.jq}/bin/jq -e '.tiles and .repos and .recent' "$tmp" > /dev/null

        ${pkgs.jq}/bin/jq -Rs '{files: {"board-snapshot.json": {content: .}}}' "$tmp" \
          | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${boardSnapshotGistId}" --input - > /dev/null
      ''}";
    };
  };

  systemd.user.timers.board-snapshot-update = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*:0/5:20";
      AccuracySec = "5s";
      Persistent = true;
    };
  };
}
