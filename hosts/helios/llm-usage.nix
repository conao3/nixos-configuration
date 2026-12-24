{
  pkgs,
  inputs,
  ...
}:
let
  llmQuota = inputs.rust-llm-quota.packages.${pkgs.stdenv.hostPlatform.system}.default;
  claudeGistId = "d8f1032c67ac68b1b97a5b46f392c44f";
  codexGistId = "c2736936496e866768fb6cb331fdaa8a";
  devinGistId = "44fd43e5011bd936361b706b76bb7a3f";
  antigravityGistId = "7258d43e276a169b50fb58994f884c47";
in
{
  systemd.user.services = {
    claude-usage-update = {
      description = "Publish Claude usage to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "claude-usage-update" ''
          set -u
          claude_bin="/etc/profiles/per-user/conao/bin/claude.conao3"
          [ -x "$claude_bin" ] || exit 0

          raw=$(${llmQuota}/bin/llm-quota usage get-claude-usage --binary "$claude_bin" 2>/dev/null) || exit 0
          usage=$(echo "$raw" | ${pkgs.jq}/bin/jq -c '
            def win: if . == null then null else
              {utilization: .Utilization, resets_at: .ResetsAt,
               limit_dollars: .LimitDollars, used_dollars: .UsedDollars,
               remaining_dollars: .RemainingDollars, locked_reason: .LockedReason}
            end;
            {five_hour: (.Raw.RateLimits.FiveHour | win),
             seven_day: (.Raw.RateLimits.SevenDay | win),
             seven_day_opus: (.Raw.RateLimits.SevenDayOpus | win),
             seven_day_sonnet: (.Raw.RateLimits.SevenDaySonnet | win)}') || exit 0
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.seven_day' >/dev/null 2>&1 || exit 0

          state_dir="$HOME/.local/share/claude-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          # Keep the plan breakdown local. The widget Gist only needs totals.
          echo "$raw" | ${pkgs.jq}/bin/jq -c --arg now "$now" '
            .Raw.RateLimits |
            {time: $now, reset: .SevenDay.ResetsAt,
             used: (if (.SevenDayBreakdown.Rows | type) == "array" and (.SevenDayBreakdown.Rows | length) > 0
                    then ([.SevenDayBreakdown.Rows[] | select(.Key == "claude_duet")] | if length > 0 then .[0].PercentOfLimit else 0 end)
                    else null end)}
          ' > "$state_dir/duet.tmp" && ${pkgs.coreutils}/bin/mv "$state_dir/duet.tmp" "$state_dir/duet.json"

          util=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.seven_day.utilization')
          history=$(${pkgs.jq}/bin/jq -c --arg at "$now" --argjson u "$util" \
            '.points = ((.points + [{at: $at, u: $u}]) | .[-2880:])' "$state") || exit 1
          echo "$history" > "$state"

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
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"claude-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${claudeGistId}" --input - >/dev/null
        ''}";
      };
    };

    codex-usage-update = {
      description = "Publish Codex usage (agent001) to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "codex-usage-update" ''
          set -u
          codex_bin="/etc/profiles/per-user/conao/bin/codex.agent001"
          [ -x "$codex_bin" ] || exit 0

          raw=$(${llmQuota}/bin/llm-quota usage get-codex-usage --binary "$codex_bin" 2>/dev/null) || exit 0
          usage=$(echo "$raw" | ${pkgs.jq}/bin/jq -c '
            (.Raw.RateLimits.Primary // null) as $w
            | if $w == null then {} else
              {email: null, plan_type: (.Plan // .Raw.RateLimits.PlanType),
               weekly: {used_percent: $w.UsedPercent,
                        resets_at: ($w.ResetsAt | strftime("%Y-%m-%dT%H:%M:%SZ")),
                        window_seconds: ($w.WindowDurationMins * 60)}}
              end') || exit 0
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.weekly' >/dev/null 2>&1 || exit 0

          state_dir="$HOME/.local/share/codex-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          used=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.weekly.used_percent')
          history=$(${pkgs.jq}/bin/jq -c --arg at "$now" --argjson u "$used" \
            '.points = ((.points + [{at: $at, u: $u}]) | .[-2880:])' "$state") || exit 1
          echo "$history" > "$state"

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
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"codex-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${codexGistId}" --input - >/dev/null
        ''}";
      };
    };

    devin-usage-update = {
      description = "Publish Devin usage to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "devin-usage-update" ''
          set -u
          cred="$HOME/.local/share/devin/credentials.toml"
          [ -s "$cred" ] || exit 0

          token=$(${pkgs.gnused}/bin/sed -n 's/^windsurf_api_key *= *"\(.*\)" *$/\1/p' "$cred" | ${pkgs.coreutils}/bin/head -n 1)
          [ -n "$token" ] || exit 0

          raw=$(${pkgs.curl}/bin/curl -s --max-time 30 -X POST \
            "https://server.codeium.com/exa.seat_management_pb.SeatManagementService/GetPlanStatus" \
            -H "x-auth-token: $token" \
            -H "Content-Type: application/json" \
            -H "Connect-Protocol-Version: 1" \
            --data '{}') || exit 0
          echo "$raw" | ${pkgs.jq}/bin/jq -e '.planStatus.planInfo.billingStrategy == "BILLING_STRATEGY_QUOTA"' >/dev/null 2>&1 || exit 0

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
             plan_start: $s.planStart, plan_end: $s.planEnd}') || exit 0
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.weekly' >/dev/null 2>&1 || exit 0

          state_dir="$HOME/.local/share/devin-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          used=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.weekly.used_percent')
          history=$(${pkgs.jq}/bin/jq -c --arg at "$now" --argjson u "$used" \
            '.points = ((.points + [{at: $at, u: $u}]) | .[-2880:])' "$state") || exit 1
          echo "$history" > "$state"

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
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"devin-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${devinGistId}" --input - >/dev/null
        ''}";
      };
    };

    antigravity-usage-update = {
      description = "Publish Antigravity usage (agent001) to the widget Gist";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.writeShellScript "antigravity-usage-update" ''
          set -u
          agy_bin="/etc/profiles/per-user/conao/bin/agy.agent001"
          [ -x "$agy_bin" ] || exit 0

          raw=$(${llmQuota}/bin/llm-quota usage get-antigravity-usage --binary "$agy_bin" 2>/dev/null) || exit 0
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
              end') || exit 0
          echo "$usage" | ${pkgs.jq}/bin/jq -e '.weekly' >/dev/null 2>&1 || exit 0

          state_dir="$HOME/.local/share/antigravity-usage"
          state="$state_dir/history.json"
          ${pkgs.coreutils}/bin/mkdir -p "$state_dir"
          [ -s "$state" ] || echo '{"points":[]}' > "$state"

          now=$(${pkgs.coreutils}/bin/date -u +%Y-%m-%dT%H:%M:%SZ)
          used=$(echo "$usage" | ${pkgs.jq}/bin/jq -r '.weekly.used_percent')
          history=$(${pkgs.jq}/bin/jq -c --arg at "$now" --argjson u "$used" \
            '.points = ((.points + [{at: $at, u: $u}]) | .[-2880:])' "$state") || exit 1
          echo "$history" > "$state"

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
             pace: pace_points}' | ${pkgs.jq}/bin/jq -Rs '{files: {"antigravity-usage.json": {content: .}}}' | ${pkgs.gh}/bin/gh api -X PATCH "/gists/${antigravityGistId}" --input - >/dev/null
        ''}";
      };
    };
  };

  systemd.user.timers = {
    claude-usage-update = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:2/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };

    codex-usage-update = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:4/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };

    devin-usage-update = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:6/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };

    antigravity-usage-update = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:8/15:20";
        AccuracySec = "5s";
        Persistent = true;
      };
    };
  };
}
