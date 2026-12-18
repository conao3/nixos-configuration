"""Read just the two Duet credit meters from the signed-in browser on eos."""

import datetime as dt
import json
import re
import subprocess
from zoneinfo import ZoneInfo

READ_METERS = r"""async () => {
  for (let i = 0; i < 40; i++) {
    const body = document.body?.innerText || "";
    const text = body.split("Claude Duet credit").at(-1);
    if (body.includes("Claude Duet credit") && text.includes("24-hour limit")) {
      const meters = text.slice(0, 500).split("USD used", 2);
      if (meters.length === 2 && meters[1].includes("24-hour limit")) {
        return {meters, zone: Intl.DateTimeFormat().resolvedOptions().timeZone};
      }
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return null;
}"""


def browser(*args, data=None):
    result = subprocess.run(
        ["chrome-devtools", *args, "--profile", "conao3"],
        timeout=18,
        check=True,
        capture_output=True,
        text=True,
        input=data,
    )
    return json.loads(result.stdout)


def read_meters():
    session = browser("session", "create-session")["SessionId"]
    try:
        steps = [
            {
                "Type": "tool",
                "Name": "navigate_page",
                "Args": {"url": "https://claude.ai/settings/usage"},
            },
            {
                "Type": "tool",
                "Name": "evaluate_script",
                "Args": {"function": READ_METERS},
            },
        ]
        response = browser(
            "mcp",
            "run-batch",
            "--session-id",
            session,
            "--steps",
            "file:///dev/stdin",
            data=json.dumps(steps),
        )
        text = response["Steps"][-1]["Result"]["content"][0]["text"]
        return json.loads(text.split("```json", 1)[1].split("```", 1)[0])
    finally:
        browser("session", "close-session", "--session-id", session)


def reset_at(text, now):
    # Interpret the displayed weekday in the browser's time zone, not helios's.
    match = re.search(r"Resets (\w+) (\d{1,2}):(\d\d) (AM|PM)", text)
    if not match:
        return None
    day, hour, minute, ampm = match.groups()
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    if day[:3] not in days:
        return None
    delta = (days.index(day[:3]) - now.weekday()) % 7
    reset = (now + dt.timedelta(days=delta)).replace(
        hour=int(hour) % 12 + (12 if ampm == "PM" else 0),
        minute=int(minute),
        second=0,
        microsecond=0,
    )
    if reset < now:
        reset += dt.timedelta(days=7)
    return reset.isoformat()


def meter(text, now, days):
    text = " ".join(text.split())
    match = re.search(r"\$([\d.,]+) / \$([\d.,]+)$", text)
    if not match:
        raise ValueError("Duet credit meter unavailable")
    used, limit = (float(x.replace(",", "")) for x in match.groups())
    if limit <= 0:
        raise ValueError("Invalid credit limit")
    return {
        "time": now.isoformat(timespec="seconds"),
        "reset": reset_at(text, now),
        "period": days * 86400000,
        "used": used,
        "limit": limit,
        "left": round(100 * max(0, limit - used) / limit, 2),
    }


if __name__ == "__main__":
    result = read_meters()
    if not result:
        raise SystemExit("Duet credit meters unavailable")
    now = dt.datetime.now(ZoneInfo(result["zone"]))
    weekly, daily = result["meters"]
    print(
        json.dumps({"duetWeek": meter(weekly, now, 7), "duetDay": meter(daily, now, 1)})
    )
