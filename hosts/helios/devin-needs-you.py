import json, os, pathlib, re, subprocess, sys, tomllib, urllib.request

API = "https://api.devin.ai"
BOT = "bot-41bc53d63ea8488486671ac5650ad6ea"
BOT_URL = "https://app.devin.ai/org/naoya-yamashita/bots/41bc53d63ea8488486671ac5650ad6ea"
PROJECT = str(pathlib.Path.home() / "ghq/github.com/conao3/idea")
CREDENTIALS = pathlib.Path.home() / ".local/share/devin/credentials.toml"
STATE = pathlib.Path(os.environ.get("XDG_STATE_HOME", pathlib.Path.home() / ".local/state")) / "devin-needs-you/seen.json"
LINK = re.compile(r"\[([^\]]{1,200})\]\(inbox:(INBOX-\d+)\)")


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
    found = {}
    for message in messages(token, org, session_id):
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
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(sorted(seen | set(found))))


if __name__ == "__main__":
    sys.exit(main())
