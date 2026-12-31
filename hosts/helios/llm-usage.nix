{
  config,
  lib,
  pkgs,
  inputs,
  ...
}:
let
  cfg = config.conao3.llmUsagePublish;
  llmQuota = inputs.rust-llm-quota.packages.${pkgs.stdenv.hostPlatform.system}.default;
in
{
  options.conao3.llmUsagePublish = {
    gists = lib.genAttrs [ "claude" "codex" "devin" "antigravity" ] (
      service:
      lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "Gist that receives ${service}-usage.json. Null turns the job off.";
      }
    );
    instances = {
      claude = lib.mkOption {
        type = lib.types.str;
        default = "claude.conao3";
        description = "Claude command whose account is measured.";
      };
      codex = lib.mkOption {
        type = lib.types.str;
        default = "codex.conao3";
        description = "Codex command whose account is measured.";
      };
      agy = lib.mkOption {
        type = lib.types.str;
        default = "agy.agent001";
        description = "Antigravity command whose account is measured.";
      };
    };
  };

  config.systemd.user.services = {
    claude-usage-update = lib.mkIf (cfg.gists.claude != null) {
      description = "Publish Claude usage to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "claude-usage-update" ''
          set -euo pipefail
          claude_bin="/etc/profiles/per-user/conao/bin/${cfg.instances.claude}"
          [ -x "$claude_bin" ] || { echo "claude-usage-update: missing executable $claude_bin" >&2; exit 1; }

          raw=$(${llmQuota}/bin/llm-quota usage get-claude-usage --include-raw --binary "$claude_bin")
          usage=$(echo "$raw" | ${pkgs.jq}/bin/jq -c '
            def win: if . == null then null else
              {utilization: .utilization, resets_at: .resets_at,
               limit_dollars: .limit_dollars, used_dollars: .used_dollars,
               remaining_dollars: .remaining_dollars, locked_reason: .locked_reason}
            end;
            {five_hour: (.Raw.rate_limits.five_hour | win),
             seven_day: (.Raw.rate_limits.seven_day | win),
             seven_day_opus: (.Raw.rate_limits.seven_day_opus | win),
             seven_day_sonnet: (.Raw.rate_limits.seven_day_sonnet | win)}')
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.seven_day' >/dev/null || { echo "claude-usage-update: missing seven_day window" >&2; exit 1; }

          state_dir="$HOME/.local/share/claude-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          # Keep the plan breakdown local. The widget Gist only needs totals.
          echo "$raw" | ${pkgs.jq}/bin/jq -c --arg now "$now" '
            .Raw.rate_limits |
            {time: $now, reset: .seven_day.resets_at,
             used: (if (.seven_day_breakdown.rows | type) == "array" and (.seven_day_breakdown.rows | length) > 0
                    then ([.seven_day_breakdown.rows[] | select(.key == "claude_duet")] | if length > 0 then .[0].percent_of_limit else 0 end)
                    else null end)}
          ' > "$state_dir/duet.tmp" && ${pkgs.coreutils}/bin/mv "$state_dir/duet.tmp" "$state_dir/duet.json"

          util=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.seven_day.utilization')
          ${pkgs.python3}/bin/python3 ${./usage/history.py} "$state" "$now" "$util" || exit 1

          echo "$usage" | ${pkgs.jq}/bin/jq -cj --arg now "$now" --slurpfile state "$state" '
            def pace_points:
              (.seven_day.resets_at | gsub("\\.[0-9]+"; "") | sub("\\+00:00$"; "Z") | fromdateiso8601) as $r
              | ($now | fromdateiso8601) as $n
              | ($r - 604800) as $s
              | [range($s; ([$n, $r] | min); 900)
                 | {at: strftime("%Y-%m-%dT%H:%M:%SZ"),
                    u: ((1000 - ((. - $s) / 604800 * 1000 | round)) / 10)}];
            {five_hour, seven_day, seven_day_opus, seven_day_sonnet,
             updated_at: $now,
             history: ($state[0].points | map({at: .at, u: (100 - .u)})),
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"claude-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${cfg.gists.claude}" --input - >/dev/null
        ''}";
      };
    };

    codex-usage-update = lib.mkIf (cfg.gists.codex != null) {
      description = "Publish Codex usage to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "codex-usage-update" ''
          set -euo pipefail
          codex_bin="/etc/profiles/per-user/conao/bin/${cfg.instances.codex}"
          [ -x "$codex_bin" ] || { echo "codex-usage-update: missing executable $codex_bin" >&2; exit 1; }

          raw=$(${llmQuota}/bin/llm-quota usage get-codex-usage --include-raw --binary "$codex_bin")
          usage=$(echo "$raw" | ${pkgs.jq}/bin/jq -c '
            (.Raw.rateLimits.primary // null) as $w
            | if $w == null then {} else
              {email: null, plan_type: (.Plan // .Raw.rateLimits.planType),
               weekly: {used_percent: $w.usedPercent,
                        resets_at: ($w.resetsAt | strftime("%Y-%m-%dT%H:%M:%SZ")),
                        window_seconds: ($w.windowDurationMins * 60)}}
              end')
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.weekly' >/dev/null || { echo "codex-usage-update: missing weekly window" >&2; exit 1; }

          state_dir="$HOME/.local/share/codex-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          used=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.weekly.used_percent')
          ${pkgs.python3}/bin/python3 ${./usage/history.py} "$state" "$now" "$used" || exit 1

          echo "$usage" | ${pkgs.jq}/bin/jq -cj --arg now "$now" --slurpfile state "$state" '
            def pace_points:
              (.weekly.resets_at | fromdateiso8601) as $r
              | ($now | fromdateiso8601) as $n
              | (.weekly.window_seconds) as $secs
              | ($r - $secs) as $s
              | [range($s; ([$n, $r] | min); 900)
                 | {at: strftime("%Y-%m-%dT%H:%M:%SZ"),
                    u: ((1000 - ((. - $s) / $secs * 1000 | round)) / 10)}];
            {email, plan_type, weekly,
             updated_at: $now,
             history: ($state[0].points | map({at: .at, u: (100 - .u)})),
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"codex-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${cfg.gists.codex}" --input - >/dev/null
        ''}";
      };
    };

    devin-usage-update = lib.mkIf (cfg.gists.devin != null) {
      description = "Publish Devin usage to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "devin-usage-update" ''
          set -euo pipefail
          cred="$HOME/.local/share/devin/credentials.toml"
          [ -s "$cred" ] || { echo "devin-usage-update: missing credentials file $cred" >&2; exit 1; }

          token=$(${pkgs.gnused}/bin/sed -n 's/^windsurf_api_key *= *"\(.*\)" *$/\1/p' "$cred" | ${pkgs.coreutils}/bin/head -n 1)
          [ -n "$token" ] || { echo "devin-usage-update: windsurf_api_key not found in $cred" >&2; exit 1; }

          raw=$(${pkgs.curl}/bin/curl -fsS --max-time 30 -X POST \
            "https://server.codeium.com/exa.seat_management_pb.SeatManagementService/GetPlanStatus" \
            -H "x-auth-token: $token" \
            -H "Content-Type: application/json" \
            -H "Connect-Protocol-Version: 1" \
            --data '{}')
          echo "$raw" | ${pkgs.jq}/bin/jq -e '.planStatus.planInfo.billingStrategy == "BILLING_STRATEGY_QUOTA"' >/dev/null || { echo "devin-usage-update: unexpected billingStrategy" >&2; exit 1; }

          usage=$(echo "$raw" | ${pkgs.jq}/bin/jq -c '
            .planStatus as $s
            | def used($rem; $reset):
                if $rem != null then 100 - $rem
                elif $reset != null then 100
                else null end;
            def win($used; $reset; $secs):
                if $used == null then null else
                  {used_percent: $used,
                   resets_at: ($reset | tonumber | strftime("%Y-%m-%dT%H:%M:%SZ")),
                   window_seconds: $secs}
                end;
            {plan: $s.planInfo.planName,
             weekly: win(used($s.weeklyQuotaRemainingPercent; $s.weeklyQuotaResetAtUnix); $s.weeklyQuotaResetAtUnix; 604800),
             daily: win(used($s.dailyQuotaRemainingPercent; $s.dailyQuotaResetAtUnix); $s.dailyQuotaResetAtUnix; 86400),
             hide_daily_quota: ($s.planInfo.hideDailyQuota // false),
             overage_balance_usd: (if $s.overageBalanceMicros == null then null else ($s.overageBalanceMicros | tonumber) / 1000000 end),
             plan_start: $s.planStart, plan_end: $s.planEnd}')
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.weekly' >/dev/null || { echo "devin-usage-update: missing weekly window" >&2; exit 1; }

          state_dir="$HOME/.local/share/devin-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          used=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.weekly.used_percent')
          ${pkgs.python3}/bin/python3 ${./usage/history.py} "$state" "$now" "$used" || exit 1

          echo "$usage" | ${pkgs.jq}/bin/jq -cj --arg now "$now" --slurpfile state "$state" '
            def pace_points:
              (.weekly.resets_at | fromdateiso8601) as $r
              | ($now | fromdateiso8601) as $n
              | (.weekly.window_seconds) as $secs
              | ($r - $secs) as $s
              | [range($s; ([$n, $r] | min); 900)
                 | {at: strftime("%Y-%m-%dT%H:%M:%SZ"),
                    u: ((1000 - ((. - $s) / $secs * 1000 | round)) / 10)}];
            {plan, weekly, daily, hide_daily_quota, overage_balance_usd, plan_start, plan_end,
             updated_at: $now,
             history: ($state[0].points | map({at: .at, u: (100 - .u)})),
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"devin-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${cfg.gists.devin}" --input - >/dev/null
        ''}";
      };
    };

    antigravity-usage-update = lib.mkIf (cfg.gists.antigravity != null) {
      description = "Publish Antigravity usage to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "antigravity-usage-update" ''
          set -euo pipefail
          agy_bin="/etc/profiles/per-user/conao/bin/${cfg.instances.agy}"
          [ -x "$agy_bin" ] || { echo "antigravity-usage-update: missing executable $agy_bin" >&2; exit 1; }

          raw=$(${llmQuota}/bin/llm-quota usage get-antigravity-usage --binary "$agy_bin")
          usage=$(echo "$raw" | ${pkgs.jq}/bin/jq -c '
            (.Windows | map(select(.PeriodType == "gemini_weekly")) | .[0] // null) as $w
            | (.Windows | map(select(.PeriodType == "gemini_5h")) | .[0] // null) as $f
            | if $w == null then {} else
              {weekly: {used_percent: $w.UsedPercent,
                        resets_at: $w.ResetsAt,
                        window_seconds: 604800},
               five_hour: (if $f == null then null else
                 {used_percent: $f.UsedPercent, resets_at: $f.ResetsAt, window_seconds: 18000}
               end)}
              end')
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.weekly' >/dev/null || { echo "antigravity-usage-update: missing weekly window" >&2; exit 1; }

          state_dir="$HOME/.local/share/antigravity-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          used=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.weekly.used_percent')
          ${pkgs.python3}/bin/python3 ${./usage/history.py} "$state" "$now" "$used" || exit 1

          echo "$usage" | ${pkgs.jq}/bin/jq -cj --arg now "$now" --slurpfile state "$state" '
            def pace_points:
              if .weekly.resets_at == null then [] else
                (.weekly.resets_at | fromdateiso8601) as $r
                | ($now | fromdateiso8601) as $n
                | (.weekly.window_seconds) as $secs
                | ($r - $secs) as $s
                | [range($s; ([$n, $r] | min); 900)
                   | {at: strftime("%Y-%m-%dT%H:%M:%SZ"),
                      u: ((1000 - ((. - $s) / $secs * 1000 | round)) / 10)}]
              end;
            {weekly, five_hour,
             updated_at: $now,
             history: ($state[0].points | map({at: .at, u: (100 - .u)})),
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"antigravity-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${cfg.gists.antigravity}" --input - >/dev/null
        ''}";
      };
    };
  };

  config.systemd.user.timers = {
    claude-usage-update = lib.mkIf (cfg.gists.claude != null) {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:2/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };

    codex-usage-update = lib.mkIf (cfg.gists.codex != null) {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:4/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };

    devin-usage-update = lib.mkIf (cfg.gists.devin != null) {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:6/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };

    antigravity-usage-update = lib.mkIf (cfg.gists.antigravity != null) {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:8/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };
  };
}
