{ pkgs }:
let
  script = pkgs.writeText "pr-body-lint.py" ''
    import json
    import re
    import sys
    from pathlib import Path

    fmt = sys.argv[1] if len(sys.argv) > 1 else "claude"
    raw = sys.stdin.read()
    if not raw.strip():
        sys.exit(0)
    try:
        payload = json.loads(raw)
    except Exception:
        sys.exit(0)

    if "toolCall" in payload:
        tc = payload["toolCall"]
        tool = tc.get("name", "")
        args = tc.get("args") or {}
    else:
        tool = payload.get("tool_name", "")
        args = payload.get("tool_input") or {}

    path = args.get("file_path") or args.get("Path") or args.get("path") or ""
    if not path:
        sys.exit(0)

    p = Path(path)
    name = p.name
    is_pr_draft = (
        ".claude-dev/drafts/pending/" in path.replace("\\", "/")
        and (name.startswith("github-pr-") or name.endswith("-pr.md"))
        and name.endswith(".md")
    )
    if not is_pr_draft:
        sys.exit(0)

    content = None
    if tool in ("Write", "write_file"):
        content = args.get("content") if "content" in args else args.get("Content")
    elif tool in ("Edit", "edit_file") and p.exists():
        text = p.read_text(encoding="utf-8", errors="replace")
        if "old_string" in args and "new_string" in args:
            old_s, new_s = args["old_string"], args["new_string"]
            content = text.replace(old_s, new_s) if args.get("replace_all") else text.replace(old_s, new_s, 1)
        elif "Target" in args and "Replacement" in args:
            content = text.replace(args["Target"], args["Replacement"])
        elif isinstance(args.get("Edits"), list):
            for ed in args["Edits"]:
                text = text.replace(ed.get("Target", ""), ed.get("Replacement", ""))
            content = text

    if not content:
        sys.exit(0)

    body = content.split("# Body", 1)[1] if "# Body" in content else content
    # Exclude Assisted-by footer and repository checklist section
    body = re.split(r"\n---\nAssisted-by:", body, maxsplit=1)[0]
    body = re.split(r"\n#{1,4}\s+Checklist\b", body, maxsplit=1, flags=re.I)[0]
    # Exclude fenced code blocks and markdown tables / images
    prose = re.sub(r"```[\s\S]*?```", "", body)
    prose = re.sub(r"~~~[\s\S]*?~~~", "", prose)
    prose_lines = [
        ln for ln in prose.splitlines()
        if ln.strip() and not re.match(r"^\s*[-*]\s+\[[ xX]\]", ln) and not ln.lstrip().startswith("|") and not ln.lstrip().startswith("<img")
    ]
    prose_text = "\n".join(prose_lines)

    spans = re.findall(r"`([^`\n]+)`", prose_text)
    plain_num_re = re.compile(r"^-?\d[\d,]*(?:\.\d+)?(?:e[+-]?\d+)?(?:\s+[A-Za-z]+)?$", re.I)
    simple_word_re = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)?$")
    unnecessary = [s for s in spans if plain_num_re.match(s) or simple_word_re.match(s)]

    # Measure prose length (English words or Japanese chars)
    no_urls = re.sub(r"https?://\S+", "", prose_text)
    ja_chars = len(re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]", no_urls))
    en_words = len(re.findall(r"[A-Za-z0-9_./:-]+", no_urls))

    errors = []
    if len(spans) > 6:
        errors.append(f"インラインコードが多すぎます ({len(spans)} 箇所、上限 6 箇所)")
    if len(unnecessary) >= 2:
        sample = ", ".join(f"`{s}`" for s in unnecessary[:6])
        errors.append(
            f"通常の文脈で意味が通る数値・型名・単純識別子をバッククォートで囲んでいます ({len(unnecessary)} 箇所: {sample})"
        )
    if ja_chars >= 30:
        if len(no_urls.replace("\n", "").replace(" ", "")) > 500:
            errors.append("日本語の PR 本文が長すぎます (500 字以内に絞ってください)")
    else:
        if en_words > 150:
            errors.append(f"PR 本文が長すぎます ({en_words} 語、上限 150 語)")

    if not errors:
        sys.exit(0)

    msg = (
        "PR 本文規約違反のため書き込みを止めました (personal/playbook/github-pr-body.md): "
        + " / ".join(errors)
        + "。diff を読めば分かる詳細を削って短く書き (英語 150 語以内・日本語 500 字以内)、バッククォートはコマンドや Markdown と衝突する語だけ 6 箇所以内に絞ってください。"
    )
    if fmt == "agy":
        print(json.dumps({"decision": "deny", "reason": msg}, ensure_ascii=False))
        sys.exit(0)
    else:
        print(msg, file=sys.stderr)
        sys.exit(2)
  '';
in
pkgs.writeShellScript "pr-body-lint-hook" ''
  set -euo pipefail
  format="''${1:-claude}"
  exec ${pkgs.python3}/bin/python3 ${script} "$format"
''
