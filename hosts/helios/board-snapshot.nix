{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.conao3.boardSnapshot) gistId;
  boardTasks = pkgs.lib.fileset.toSource {
    root = ./usage;
    fileset = ./usage/board_tasks.py;
  };
in
{
  options.conao3.boardSnapshot.gistId = lib.mkOption {
    type = lib.types.nullOr lib.types.str;
    default = null;
    description = "Gist that receives board-snapshot.json. Null turns the job off.";
  };

  config.systemd.user.services.board-snapshot-update = lib.mkIf (gistId != null) {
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
          | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${gistId}" --input - > /dev/null
      ''}";
    };
  };

  config.systemd.user.timers.board-snapshot-update = lib.mkIf (gistId != null) {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*:0/5:20";
      AccuracySec = "5s";
      Persistent = true;
    };
  };
}
