import json, os, pathlib, re, subprocess, sys, tomllib, urllib.request

API = "https://api.devin.ai"
BOT = "bot-41bc53d63ea8488486671ac5650ad6ea"
BOT_URL_PREFIX = "https://app.devin.ai/org/naoya-yamashita/bots/"
BOT_URL = BOT_URL_PREFIX + BOT.removeprefix("bot-")
PROJECT = str(pathlib.Path.home() / "ghq/github.com/conao3/idea")
CREDENTIALS = pathlib.Path.home() / ".local/share/devin/credentials.toml"
STATE_DIR = pathlib.Path(os.environ.get("XDG_STATE_HOME", pathlib.Path.home() / ".local/state")) / "devin-needs-you"
STATE = STATE_DIR / "seen.json"
WATCHES = STATE_DIR / "watches.json"
LINK = re.compile(r"\[([^\]]{1,200})\]\(inbox:([A-Z][A-Z0-9_-]*-\d+)\)")
WATCH_STATUS_WORDS = r"done|blocked|completed|failed|完了|止まった"


def call(token, path):
    request = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {token}", "User-Agent": "devin-needs-you/1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def messages(token, org, session_id):
    items, cursor = [], None
    while True:
        page = call(token, f"/v3/organizations/{org}/sessions/{session_id}/messages?first=200" + (f"&after={cursor}" if cursor else ""))
        items += page["items"]
        cursor = page.get("end_cursor")
        if not page.get("has_next_page") or not cursor:
            return items


def atomic_write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, path)


def load_watches(path=WATCHES):
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    return data if isinstance(data, list) else []


def bot_url(bot):
    return BOT_URL_PREFIX + bot.removeprefix("bot-")


def watch_pattern(watch_id):
    return re.compile(
        r"\[" + re.escape(watch_id) + r"(?:\s+[^\]]{1,60})?\s+(" + WATCH_STATUS_WORDS + r")\]",
        re.IGNORECASE,
    )


def slice_after_watch(items, session_id, watch):
    after = watch.get("after")
    if after and watch.get("session_id") in (None, session_id):
        ids = [m.get("event_id") for m in items]
        if after in ids:
            return items[ids.index(after) + 1:]
        created_at = watch.get("created_at")
        if created_at is not None:
            return [m for m in items if (m.get("created_at") or 0) >= created_at]
    return items


def match_watch(items, session_id, watch):
    pattern = watch_pattern(watch["id"])
    tail = slice_after_watch(items, session_id, watch)
    devin_tail = [m for m in tail if m.get("source") == "devin"]
    for idx, msg in enumerate(devin_tail):
        match = pattern.search(msg.get("message", ""))
        if match:
            return match.group(1), devin_tail[idx:]
    return None, []


def watch_prompt(watch, status, matched_messages):
    chunks = []
    total = 0
    for msg in matched_messages:
        body = (msg.get("message") or "").strip()
        if not body:
            continue
        piece = f"- ({msg.get('event_id', '')})\n{body}"
        if total + len(piece) > 4000 and chunks:
            chunks.append("... (truncated; run `devin-bot list-messages` to inspect full output)")
            break
        chunks.append(piece)
        total += len(piece)
    excerpt = "\n\n".join(chunks)
    bot = watch.get("bot") or BOT
    after = watch.get("after") or ""
    after_flag = f" --after {after}" if after else ""
    return f"""[helios devin-needs-you] Devin Bot から依頼 `{watch["id"]}` の報告が届きました ({status})。

{excerpt}

Bot の会話: {bot_url(bot)}

1. `~/ghq/github.com/conao3/agents-share/tools/devin-bot list-messages --bot {bot}{after_flag}` で報告前後の発言と添付内容を確認する。
2. 対象リポジトリの PR、CI、commit、本番反映を一次確認し、必要な検証や監査を実施してユーザーへ報告する。
"""


def send_watch_notification(watch, status, matched_messages, runner=subprocess.run):
    cmd = ["t3", "thread", "send", "--mode", "queue"]
    if watch.get("environment"):
        cmd += ["--environment", watch["environment"]]
    cmd += [watch["thread_id"], watch_prompt(watch, status, matched_messages)]
    return runner(cmd, check=True, capture_output=True, text=True)


def process_watches(watches, fetch_bot, runner=subprocess.run):
    remaining = []
    delivered = []
    for watch in watches:
        try:
            bot = watch.get("bot") or BOT
            session_id, items = fetch_bot(bot)
            status, matched = match_watch(items, session_id, watch)
            if not status:
                remaining.append(watch)
                continue
            send_watch_notification(watch, status, matched, runner=runner)
            delivered.append((watch["id"], watch["thread_id"], status))
        except Exception as error:
            print(f"watch {watch.get('id')} failed: {error}", file=sys.stderr)
            remaining.append(watch)
    return remaining, delivered


def prompt(cards):
    lines = "\n".join(f"- {key}: {label}\n  > {excerpt}" for key, label, excerpt in cards)
    return f"""[helios devin-needs-you] Devin Bot「devin master」に新しい承認カード (Needs you) が出ました。

{lines}

Bot の会話: {BOT_URL}

1. agents-share `notes/playbook/devin-bot-delegate.md` と idea `projects/20261119-poke-devin-bots/bot-structure.md`「承認カード (Needs you)」を読む。
2. `~/ghq/github.com/conao3/agents-share/tools/devin-bot list-messages --bot {BOT} --limit 20` でカード前後の会話を読み、何を求めているかを確かめる。
3. master のルールでカードが要らない操作なら、master にそう伝えて片付けさせる。エージェントが代わりにできる操作 (GitHub や Devin の設定など、ユーザーが許可済みの範囲) は実施し、master に伝えてカードを閉じさせる。
4. ユーザーの判断や操作が要るもの (外部への公開・送信、お金がかかるもの、許可の無い権限の付与) だけを、選択肢と推奨を添えてユーザーに確認する。
"""


def main():
    token = tomllib.loads(CREDENTIALS.read_text())["windsurf_api_key"]
    org = call(token, "/v3/self")["org_id"]
    session_id = call(token, f"/v3/organizations/{org}/sessions/{BOT}")["session_id"]
    default_items = messages(token, org, session_id)
    found = {}
    for message in default_items:
        if message.get("source") != "devin":
            continue
        text = " ".join(message.get("message", "").split())
        for match in LINK.finditer(text):
            label, key = match.groups()
            found.setdefault(f"{session_id}:{key}", (key, label, text[max(0, match.start() - 250):match.end()]))
    first_run = not STATE.exists()
    seen = set() if first_run else set(json.loads(STATE.read_text()))
    new = [card for ident, card in found.items() if ident not in seen]
    if new and not first_run:
        title = "Devin Needs you: " + ", ".join(f"{key} {label}" for key, label, _ in new)
        thread = subprocess.run(["t3", "thread", "start", "--json", "--title", title[:120], PROJECT, prompt(new)],
                                check=True, capture_output=True, text=True).stdout
        print(f"started a thread for {[key for key, _, _ in new]}: {thread.strip()[:200]}")
    atomic_write_json(STATE, sorted(seen | set(found)))

    watches = load_watches(WATCHES)
    if watches:
        cache = {BOT: (session_id, default_items)}

        def fetch_bot(bot):
            if bot not in cache:
                sid = call(token, f"/v3/organizations/{org}/sessions/{bot}")["session_id"]
                cache[bot] = (sid, messages(token, org, sid))
            return cache[bot]

        remaining, delivered = process_watches(watches, fetch_bot)
        if delivered:
            atomic_write_json(WATCHES, remaining)
            for watch_id, thread_id, status in delivered:
                print(f"delivered watch {watch_id} ({status}) to thread {thread_id}")


if __name__ == "__main__":
    sys.exit(main())
