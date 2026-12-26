"""Read Google usage limits, Exa balances and Duet credits in the local Chrome profile."""

import datetime as dt
import json
import math
import re
import subprocess
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from settings import setting

READ_METERS = r"""async () => {
  if (location.origin !== "https://claude.ai" || location.pathname === "/login") return null;
  const expected = EXPECTED_PROFILE;
  const response = await fetch("/api/account", {credentials: "include"});
  if (!response.ok) return null;
  const account = await response.json();
  if (account.email_address !== expected.Email ||
      !account.memberships?.some(m => m.organization?.uuid === expected.OrganizationId)) {
    return null;
  }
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


_active_session = ContextVar("active_session", default=None)


@contextmanager
def browser_session():
    session = browser("session", "create-session")["SessionId"]
    token = _active_session.set(session)
    try:
        yield session
    finally:
        _active_session.reset(token)
        browser("session", "close-session", "--session-id", session)


def read_meters(url, script, session=None):
    if session is None:
        session = _active_session.get()
    if session is None:
        with browser_session() as session:
            return read_meters(url, script, session)
    steps = [
        {
            "Type": "tool",
            "Name": "navigate_page",
            "Args": {"url": url},
        },
        {
            "Type": "tool",
            "Name": "evaluate_script",
            "Args": {"function": script},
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
    if "```json" not in text:
        raise ValueError("Browser did not return usage data")
    return json.loads(text.split("```json", 1)[1].split("```", 1)[0])


def reset_at(text, now):
    # Interpret the displayed date in the browser's time zone, not helios's.
    # claude.ai shows either "Resets Sat 5:00 AM" or "Resets Dec 27, 5:00 AM".
    match = re.search(r"Resets (\w+)( \d{1,2},)? (\d{1,2}):(\d\d) (AM|PM)", text)
    if not match:
        return None
    word, date, hour, minute, ampm = match.groups()
    time = {
        "hour": int(hour) % 12 + (12 if ampm == "PM" else 0),
        "minute": int(minute),
        "second": 0,
        "microsecond": 0,
    }
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
    months += ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    if date:
        if word[:3] not in months:
            return None
        month = months.index(word[:3]) + 1
        year = now.year + (month < now.month)
        return now.replace(
            year=year, month=month, day=int(date[:-1]), **time
        ).isoformat()
    if word[:3] not in days:
        return None
    delta = (days.index(word[:3]) - now.weekday()) % 7
    reset = (now + dt.timedelta(days=delta)).replace(**time)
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
    }


READ_GEMINI = r"""async () => {
  const account = EXPECTED_ACCOUNT;
  for (let i = 0; i < 40; i++) {
    if ((location.hostname === "www.google.com" || location.hostname === "google.com")
        && location.pathname.startsWith("/sorry")) return null;
    if (location.hostname === "accounts.google.com") return null;
    const active = [...document.querySelectorAll("a[aria-label]")].some(
      a => a.ariaLabel.toLowerCase().split(/[\s(),]+/).includes(account)
    );
    const meters = ["current", "weekly"].map(
      key => document.querySelector('[data-testid="' + key + '-usage"]')?.innerText
    );
    if (active && meters.every(text => text?.includes("%"))) {
      const basePath = location.pathname.match(/^(\/u\/\d+)/)?.[1] || "";
      return {meters, basePath, zone: Intl.DateTimeFormat().resolvedOptions().timeZone};
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return null;
}"""


def gemini_meter(text, now, hours):
    match = re.search(r"([\d.]+)%\s*使用中", text)
    if not match or not 0 <= (used := float(match[1])) <= 100:
        raise ValueError("Gemini usage unavailable")

    # A new window may have no reset time until the first request.
    reset = None
    clock = re.search(r"(\d{1,2}):(\d\d)\s*にリセット", text)
    if clock:
        reset = now.replace(
            hour=int(clock[1]), minute=int(clock[2]), second=0, microsecond=0
        )
        if hours == 168:
            date = re.search(r"(\d+)月(\d+)日", text)
            if not date:
                raise ValueError("Missing weekly reset date")
            month, day = map(int, date.groups())
            reset = reset.replace(
                year=now.year + (month < now.month), month=month, day=day
            )
        elif reset < now:
            reset += dt.timedelta(days=1)
        if not now < reset <= now + dt.timedelta(hours=hours):
            raise ValueError("Gemini reset outside quota window")
    return {
        "time": now.isoformat(timespec="seconds"),
        "reset": reset.isoformat() if reset else None,
        "period": hours * 3600000,
        "left": round(100 - used, 2),
    }


GEMINI_BASE_PATH_RE = re.compile(r"^(?:/u/\d+)?$")
GEMINI_BASE_CACHE = Path.home() / ".local/share/llm-usage/gemini-base-path.json"
GEMINI_TAB_CACHE = Path.home() / ".local/share/cwire/gemini/conao3/tab.json"


def cached_gemini_base_path(email, paths=(GEMINI_BASE_CACHE, GEMINI_TAB_CACHE)):
    for path in paths:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (
            isinstance(data, dict)
            and str(data.get("Email", "")).lower() == email
            and isinstance(data.get("BasePath"), str)
            and GEMINI_BASE_PATH_RE.match(data["BasePath"])
        ):
            return data["BasePath"]
    return None


def save_gemini_base_path(email, base_path, path=GEMINI_BASE_CACHE):
    if not (isinstance(base_path, str) and GEMINI_BASE_PATH_RE.match(base_path)):
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"Email": email, "BasePath": base_path}))
    except OSError:
        pass


def google_email():
    profile = Path.home() / ".local/share/cwire/gemini/conao3/profile.json"
    email = json.loads(profile.read_text())["Email"].lower()
    if "@" not in email:
        raise ValueError("Missing Gemini account")
    return email


READ_COLAB = r"""async () => {
  const account = EXPECTED_ACCOUNT;
  for (let i = 0; i < 20; i++) {
    if (location.hostname !== "colab.research.google.com" || location.pathname.startsWith("/sorry"))
      return null;
    const active = [...document.querySelectorAll("a[aria-label]")].some(
      a => a.ariaLabel.toLowerCase().split(/[\s(),]+/).includes(account)
    );
    if (active) {
      const response = await fetch("/tun/m/ccu-info?authuser=" + EXPECTED_INDEX, {credentials: "include"});
      if (!response.ok) return null;
      const ccu = JSON.parse((await response.text()).replace(/^\)\]\}'\n/, ""));
      return {ccu, zone: Intl.DateTimeFormat().resolvedOptions().timeZone};
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return null;
}"""


def colab_meter(payload, now):
    ccu = payload.get("ccu")
    if not isinstance(ccu, list) or len(ccu) < 3:
        raise ValueError("Missing Colab and Exa balances")
    balance, rate, assignments = ccu[:3]
    if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in ccu[:3]):
        raise ValueError("Invalid Colab usage")
    return {
        "colab": dict(
            time=now.isoformat(timespec="seconds"),
            reset=None,
            period=30 * 86400000,
            balance=round(float(balance), 2),
            grant=2000,
            rate=round(float(rate), 2),
            assignments=int(assignments),
        )
    }


def colab():
    email = google_email()
    match = re.fullmatch(r"/u/(\d+)", cached_gemini_base_path(email) or "")
    indices = [int(match[1])] if match else []
    script = READ_COLAB.replace("EXPECTED_ACCOUNT", json.dumps(email))
    for index in dict.fromkeys([*indices, 0, 1, 2, 3]):
        result = read_meters(
            f"https://colab.research.google.com/?authuser={index}",
            script.replace("EXPECTED_INDEX", str(index)),
        )
        if result:
            return colab_meter(result, dt.datetime.now(ZoneInfo(result["zone"])))
    raise ValueError("Colab usage unavailable")


def google_usage(url, reader, service):
    email = google_email()
    script = reader.replace("EXPECTED_ACCOUNT", json.dumps(email))
    base_path = cached_gemini_base_path(email)
    result = None
    if base_path is not None:
        result = read_meters(
            url.format(base_path) + "?hl=ja",
            script,
        )
    if not result:
        result = read_meters(
            url.format("") + "?"
            + urlencode({"authuser": email, "hl": "ja"}),
            script,
        )
    if not result:
        raise ValueError(f"{service} usage unavailable")
    if "basePath" in result and result["basePath"] != base_path:
        save_gemini_base_path(email, result["basePath"])
    return result, dt.datetime.now(ZoneInfo(result["zone"]))


def gemini():
    result, now = google_usage("https://gemini.google.com{}/usage", READ_GEMINI, "Gemini")
    current, weekly = result["meters"]
    return {
        "geminiFiveHour": gemini_meter(current, now, 5),
        "geminiWeek": gemini_meter(weekly, now, 168),
    }


# The home page creates an untitled notebook. Only open this featured notebook.
NOTEBOOK_URL = setting("notebook", "url")

READ_NOTEBOOK = r"""async () => {
  const account = EXPECTED_ACCOUNT;
  let opened = false, requested = false, readings = 0;
  for (let i = 0; i < 40; i++) {
    if (location.hostname === "accounts.google.com" || location.pathname.startsWith("/sorry")) return null;
    const active = [...document.querySelectorAll("a[aria-label]")].some(
      a => a.ariaLabel.toLowerCase().split(/[\s(),]+/).includes(account)
    );
    if (location.hostname !== "notebook.google.com" || !location.pathname.endsWith(FEATURED_PATH)) return null;
    if (active && !opened) {
      const settings = document.querySelector('button[aria-label="設定"]');
      if (settings?.checkVisibility()) {
        settings.click();
        opened = true;
      }
    } else if (active && !requested) {
      const usage = [...document.querySelectorAll('[role="menuitem"], button')].find(
        el => el.checkVisibility() && /使用量|Usage/i.test(el.innerText)
      );
      if (usage) {
        usage.click();
        requested = true;
      }
    } else if (active) {
      const dialog = document.querySelector("usage-limits-dialog");
      const text = dialog?.innerText;
      // Percentages can render before the reset times.
      if (text?.includes("%") && (text.match(/リセット|reset/gi)?.length >= 2 || ++readings >= 9))
        return {text, zone: Intl.DateTimeFormat().resolvedOptions().timeZone};
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return null;
}"""


def dated_reset(now, month, day, hour, minute):
    reset = now.replace(
        year=now.year + (month < now.month), month=month, day=day,
        hour=hour, minute=minute, second=0, microsecond=0,
    )
    if reset <= now:
        reset = reset.replace(year=now.year + 1)
    return reset


def notebook_meter(section, now, hours):
    match = re.search(r"(?<![-\d.])([\d.]+)%\s*(?:使用済み|使用中|used)", section, re.I)
    if not match or not 0 <= (used := float(match[1])) <= 100:
        raise ValueError("Notebook usage unavailable")
    reset = None
    clock = re.search(r"(?<!\d)(\d{1,2}):(\d\d)\s*(AM|PM)?", section, re.I)
    if clock:
        hour, minute = map(int, clock.group(1, 2))
        if clock[3]:
            if not 1 <= hour <= 12:
                raise ValueError("Invalid Notebook clock")
            hour = hour % 12 + (12 if clock[3].upper() == "PM" else 0)
        if hours == 168:
            date = re.search(r"(\d+)月(\d+)日", section)
            if date:
                month, day = map(int, date.groups())
            else:
                date = re.search(r"\b([A-Za-z]{3})\s+(\d+)\b", section)
                if not date:
                    raise ValueError("Missing Notebook weekly reset date")
                month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(date[1].title()) + 1
                day = int(date[2])
            reset = dated_reset(now, month, day, hour, minute)
        else:
            reset = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if reset <= now:
                reset += dt.timedelta(days=1)
        # At zero usage the provisional reset can round past the end of the window.
        if not now < reset <= now + dt.timedelta(hours=hours, minutes=5):
            raise ValueError("Notebook reset outside quota window")
    return {
        "time": now.isoformat(timespec="seconds"),
        "reset": reset.isoformat() if reset else None,
        "period": hours * 3600000,
        "left": round(100 - used, 2),
    }


def notebook_meters(text, now):
    current, weekly = re.split(r"1\s*週間の上限|Weekly limit", text, maxsplit=1, flags=re.I)
    return {
        "notebookFiveHour": notebook_meter(current, now, 5),
        "notebookWeek": notebook_meter(weekly, now, 168),
    }


def notebook():
    if not NOTEBOOK_URL:
        raise ValueError("Missing notebook URL")
    email = google_email()
    result = read_meters(
        NOTEBOOK_URL + "?" + urlencode({"authuser": email, "hl": "ja"}),
        READ_NOTEBOOK.replace("EXPECTED_ACCOUNT", json.dumps(email)).replace(
            "FEATURED_PATH", json.dumps(urlsplit(NOTEBOOK_URL).path)
        ),
    )
    if not result:
        raise ValueError("Notebook usage unavailable")
    return notebook_meters(result["text"], dt.datetime.now(ZoneInfo(result["zone"])))


READ_AI_CREDITS = r"""async () => {
  const account = EXPECTED_ACCOUNT;
  let opened = false;
  for (let i = 0; i < 40; i++) {
    if (location.hostname === "accounts.google.com" || location.pathname.startsWith("/sorry")) return null;
    const link = [...document.querySelectorAll("a[aria-label]")].find(
      a => a.ariaLabel.toLowerCase().split(/[\s(),]+/).includes(account)
    );
    if (!opened && link?.checkVisibility()) {
      link.click();
      opened = true;
    }
    const wrap = document.querySelector(".credits-info-wrapper");
    if (opened && /クレジット|credit/i.test(wrap?.innerText)) {
      const basePath = location.pathname.match(/^(\/u\/\d+)/)?.[1] || "";
      return {text: wrap.innerText, basePath, zone: Intl.DateTimeFormat().resolvedOptions().timeZone};
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return null;
}"""


def monthly_period(reset):
    if not reset:
        return 30 * 86400000
    if isinstance(reset, str):
        reset = dt.datetime.fromisoformat(reset)
    last_day = reset.replace(day=1) - dt.timedelta(days=1)
    start = last_day.replace(day=min(reset.day, last_day.day))
    return int((reset - start).total_seconds() * 1000)


def ai_credits_meter(text, now, limit=25000):
    match = re.search(
        r"(?<![-\d.,])(\d{1,3}(?:,\d{3})+|\d+)\s*(?:Google\s+Flow\s+)?(?:クレジット|credits?\b)",
        text, re.I,
    )
    if not match:
        raise ValueError("Google AI credits unavailable")
    remaining = int(match[1].replace(",", ""))
    reset = None
    date = re.search(r"(\d+)月(\d+)日の(\d{1,2}):(\d\d)\s*にリセット", text)
    if date:
        reset = dated_reset(now, *map(int, date.groups()))
        if not now < reset <= now + dt.timedelta(days=32):
            raise ValueError("Google AI credit reset outside quota window")
    return {
        "googleAiCredits": {
            "time": now.isoformat(timespec="seconds"),
            "reset": reset.isoformat() if reset else None,
            "period": monthly_period(reset),
            "left": round(min(100.0, remaining / limit * 100), 2),
            "remaining": remaining,
            "limit": limit,
        }
    }


def ai_credits():
    result, now = google_usage("https://flow.google.com{}/", READ_AI_CREDITS, "Google AI credits")
    return ai_credits_meter(result["text"], now)


def fetch_exa():
    data = read_meters("https://dashboard.exa.ai/billing", """async () => {
        if (location.origin !== "https://dashboard.exa.ai") throw Error("Exa login required");
        const response = await fetch("/api/get-credits");
        if (!response.ok) throw Error("Exa credits unavailable");
        return response.json();
    }""")
    balance = round(max(0, int(data["availableCents"])) / 100, 2)
    entry = min(
        (c for c in data.get("expiringCredits") or [] if c["balanceCents"] > 0),
        key=lambda c: dt.datetime.fromisoformat(c["expiresAt"]),
        default=None,
    )
    stamp = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    return {"exa": dict(time=stamp, reset=entry["expiresAt"] if entry else None,
                        period=30 * 86400000, balance=balance,
                        expiring=round(entry["balanceCents"] / 100, 2) if entry else 0.0)}


def duet():
    profile = Path.home() / ".local/share/cwire/duet/conao3/profile.json"
    account = json.loads(profile.read_text())
    expected = {key: account[key] for key in ("Email", "OrganizationId")}
    result = read_meters(
        "https://claude.ai/settings/usage",
        READ_METERS.replace("EXPECTED_PROFILE", json.dumps(expected)),
    )
    if not result:
        raise ValueError("Duet credit meters unavailable")
    now = dt.datetime.now(ZoneInfo(result["zone"]))
    weekly, daily = result["meters"]
    return {"duetWeek": meter(weekly, now, 7), "duetDay": meter(daily, now, 1)}


FETCHERS = {
    "gemini": gemini,
    "notebook": notebook,
    "ai-credits": ai_credits,
    "exa": fetch_exa,
    "colab": colab,
    "duet": duet,
}


def run_batch(targets):
    items, errors = {}, {}
    with browser_session():
        for target in dict.fromkeys(targets):
            try:
                items.update(FETCHERS[target]())
            except Exception as exc:
                errors[target] = type(exc).__name__
    return {"items": items, "errors": errors}


if __name__ == "__main__":
    target, *rest = sys.argv[1:] or ["duet"]
    if target == "batch":
        print(json.dumps(run_batch(rest)))
    elif target in FETCHERS and not rest:
        print(json.dumps(FETCHERS[target]()))
    else:
        raise SystemExit("Expected a meter name or batch followed by meter names")
