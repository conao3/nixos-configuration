"""Deny direct 1Password CLI use in agent shell commands.

Blocks `op` on this host, and `op` / `op-agent` run on another host over ssh.
Reads a PreToolUse payload on stdin; argv[1] selects the agent's reply format.

The command is tokenized as shell, so `op` inside quotes, arguments, comments,
and heredoc data is ignored. Scripts reached through variables, files, or pipes
are not followed.
"""

from __future__ import annotations

import json
import re
import shlex
import sys

MESSAGE = (
    "`op` の直接実行と、ssh 先での `op` / `op-agent` の実行は止めた。"
    "1Password の値は、いま動いているホストの `op-agent` で取得する (引数は `op` と同じ)。"
    "ブラウザへの入力は 1Password 拡張機能で行う (personal/notes/1password.md)。"
)

MAX_DEPTH = 20
EXPANDED = "_"  # stands for the unknown result of a local expansion
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*(\[[^\]]*\])?\+?=")
PREFIX_KEYWORDS = {"if", "then", "elif", "else", "do", "while", "until", "!", "{"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
SHELL_VALUE_OPTIONS = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}
SSH_VALUE_FLAGS = "BbcDEeFIiJLlmOoPpQRSWw"

# Commands that run their operands as a command: options that take a separate
# value, and the number of operands before the command.
WRAPPERS = {
    ",": ((), 0),
    "builtin": ((), 0),
    "chronic": ((), 0),
    "command": ((), 0),
    "doas": (("-u", "-C"), 0),
    "env": (("-u", "--unset", "-C", "--chdir"), 0),
    "exec": (("-a",), 0),
    "ionice": (("-c", "--class", "-n", "--classdata"), 0),
    "nice": (("-n", "--adjustment"), 0),
    "nohup": ((), 0),
    "setsid": ((), 0),
    "stdbuf": (("-i", "--input", "-o", "--output", "-e", "--error"), 0),
    "sudo": (
        ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt")
        + ("-C", "--close-from", "-D", "--chdir", "-T", "--command-timeout"),
        0,
    ),
    "systemd-run": (("-p", "--property", "-u", "--unit", "-E", "--setenv", "--slice"), 0),
    "time": (("-f", "--format", "-o", "--output"), 0),
    "timeout": (("-k", "--kill-after", "-s", "--signal"), 1),
    "xargs": (
        ("-a", "--arg-file", "-d", "--delimiter", "-E", "-I", "-L", "--max-lines")
        + ("-n", "--max-args", "-P", "--max-procs", "-s", "--max-chars"),
        0,
    ),
}


class Command:
    def __init__(self) -> None:
        self.words: list[str] = []
        self.stdin: list[str] = []


class Parser:
    """Collect simple commands, including those in command substitutions."""

    def __init__(self, text: str, depth: int = 0) -> None:
        self.text = text
        self.pos = 0
        self.depth = depth
        self.commands: list[Command] = []
        self.heredocs: list[tuple[Command, str, bool, bool]] = []

    def parse(self, closer: str = "") -> None:
        """Parse until the end of the text, or through an unmatched `closer`."""
        text = self.text
        command = Command()
        cases: list[str] = []
        parens = 0

        def finish() -> None:
            nonlocal command
            if command.words:
                self.commands.append(command)
            command = Command()

        while self.pos < len(text):
            char = text[self.pos]
            if cases and cases[-1] == "pattern" and not char.isspace():
                self.skip_case_pattern(cases)
                continue
            if text.startswith("\\\n", self.pos):
                self.pos += 2
            elif char == "\n":
                self.pos += 1
                self.read_heredocs()
                if command.words[:1] != ["case"]:
                    finish()
            elif char.isspace():
                self.pos += 1
            elif char == "#":
                self.skip_comment()
            elif text.startswith("((", self.pos) and not command.words:
                self.skip_arithmetic(2)
            elif char == "(":
                self.pos += 1
                if text.startswith(")", self.pos):  # function definition
                    self.pos += 1
                    command = Command()
                else:
                    finish()
                    parens += 1
            elif char == ")":
                self.pos += 1
                finish()
                if parens:
                    parens -= 1
                elif closer == ")":
                    return
            elif char == "`" and closer == "`":
                self.pos += 1
                finish()
                return
            elif char in ";|&":
                if text.startswith("&>", self.pos):
                    self.pos += 1
                    self.redirect(command)
                    continue
                finish()
                if cases and text.startswith((";;", ";&"), self.pos):
                    cases[-1] = "pattern"
                    self.pos += 2
                    if text.startswith("&", self.pos):
                        self.pos += 1
                else:
                    self.pos += 1
            elif char in "<>" and not text.startswith(("<(", ">("), self.pos):
                self.redirect(command)
            else:
                start = self.pos
                word = self.word(closer)
                if word.isdigit() and text[self.pos : self.pos + 1] in ("<", ">"):
                    continue  # file descriptor
                if ASSIGNMENT.fullmatch(word) and text.startswith("(", self.pos):
                    self.skip_array(closer)
                    continue
                raw = text[start : self.pos]
                if not command.words and raw in PREFIX_KEYWORDS:
                    continue
                if not command.words and raw == "esac" and cases:
                    cases.pop()
                    continue
                command.words.append(word)
                if raw == "in" and command.words[0] == "case" and len(command.words) == 3:
                    command = Command()
                    cases.append("pattern")
        self.read_heredocs()
        finish()

    def skip_case_pattern(self, cases: list[str]) -> None:
        if re.compile(r"esac(?!\w)").match(self.text, self.pos):
            self.pos += 4
            cases.pop()
            return
        if self.text[self.pos] == "#":
            self.skip_comment()
            return
        if self.text[self.pos] == "(":
            self.pos += 1
        while self.pos < len(self.text) and self.text[self.pos] != ")":
            if self.text[self.pos].isspace() or self.text[self.pos] in "|;&<>(":
                self.pos += 1
            else:
                self.word()
        self.pos += 1
        cases[-1] = "body"

    def skip_comment(self) -> None:
        end = self.text.find("\n", self.pos)
        self.pos = len(self.text) if end < 0 else end

    def skip_array(self, closer: str) -> None:
        self.pos += 1
        while self.pos < len(self.text) and self.text[self.pos] != ")":
            char = self.text[self.pos]
            if char == "#":
                self.skip_comment()
            elif char.isspace() or char in ";|&<>(":
                self.pos += 1
            elif char == closer:
                return
            else:
                self.word(closer)
        self.pos += 1

    def skip_arithmetic(self, opened: int) -> None:
        """Skip `((...))`, still collecting the substitutions inside."""
        self.pos += opened
        while self.pos < len(self.text) and opened:
            char = self.text[self.pos]
            if char in "$`" and self.expansion():
                continue
            opened += {"(": 1, ")": -1}.get(char, 0)
            self.pos += 1

    def nested(self, closer: str) -> None:
        if self.depth >= MAX_DEPTH:
            self.pos = len(self.text)
            return
        inner = Parser(self.text, self.depth + 1)
        inner.pos = self.pos
        inner.parse(closer)
        self.pos = inner.pos
        self.commands += inner.commands

    def expansion(self) -> bool:
        """Consume a `$...` or backtick expansion; False when it is a plain character."""
        text = self.text
        if text.startswith("$((", self.pos):
            self.pos += 1
            self.skip_arithmetic(2)
        elif text.startswith("$(", self.pos):
            self.pos += 2
            self.nested(")")
        elif text.startswith("${", self.pos):
            self.pos += 2
            while self.pos < len(text) and text[self.pos] != "}":
                char = text[self.pos]
                if char == "\\":
                    self.pos += 2
                elif char == '"':
                    self.double_quoted()
                elif not (char in "$`" and self.expansion()):
                    self.pos += 1
            self.pos += 1
        elif text.startswith("`", self.pos):
            self.pos += 1
            self.nested("`")
        else:
            return False
        return True

    def double_quoted(self) -> str:
        text = self.text
        out = []
        self.pos += 1
        while self.pos < len(text) and text[self.pos] != '"':
            char = text[self.pos]
            if char == "\\" and self.pos + 1 < len(text):
                following = text[self.pos + 1]
                if following != "\n":
                    out.append(following if following in '$`"\\' else char + following)
                self.pos += 2
                continue
            if char in "$`" and self.expansion():
                out.append(EXPANDED)
                continue
            out.append(char)
            self.pos += 1
        self.pos += 1
        return "".join(out)

    def word(self, closer: str = "") -> str:
        """Read one word with its quotes removed."""
        text = self.text
        out = []
        while self.pos < len(text):
            char = text[self.pos]
            if text.startswith(("<(", ">("), self.pos):
                self.pos += 2
                self.nested(")")
                out.append(EXPANDED)
            elif char.isspace() or char in ";|&<>()" or (char == "`" and closer == "`"):
                break
            elif char == "\\":
                if text[self.pos + 1 : self.pos + 2] != "\n":
                    out.append(text[self.pos + 1 : self.pos + 2])
                self.pos += 2
            elif char == "'" or text.startswith("$'", self.pos):
                ansi = char == "$"
                self.pos += 2 if ansi else 1
                begin = self.pos
                while self.pos < len(text) and text[self.pos] != "'":
                    self.pos += 2 if ansi and text[self.pos] == "\\" else 1
                out.append(text[begin : self.pos])
                self.pos += 1
            elif char == '"':
                out.append(self.double_quoted())
            elif char in "$`" and self.expansion():
                out.append(EXPANDED)
            else:
                out.append(char)
                self.pos += 1
        return "".join(out)

    def skip_blanks(self) -> None:
        while self.text[self.pos : self.pos + 1] in (" ", "\t"):
            self.pos += 1

    def redirect(self, command: Command) -> None:
        operator = re.compile(r"<<<|<<-|<<|<>|<&|>>|>&|>\||<|>").match(self.text, self.pos)
        assert operator
        self.pos = operator.end()
        self.skip_blanks()
        start = self.pos
        target = self.word()
        if operator[0] == "<<<":
            command.stdin.append(target)
        elif operator[0] in ("<<", "<<-"):
            quoted = any(char in "'\"\\" for char in self.text[start : self.pos])
            self.heredocs.append((command, target, quoted, operator[0] == "<<-"))

    def read_heredocs(self) -> None:
        for command, delimiter, quoted, tabs in self.heredocs:
            lines = []
            while self.pos < len(self.text):
                end = self.text.find("\n", self.pos)
                end = len(self.text) if end < 0 else end
                line = self.text[self.pos : end]
                self.pos = min(end + 1, len(self.text))
                line = line.lstrip("\t") if tabs else line
                if line == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            command.stdin.append(body)
            if not quoted and self.depth < MAX_DEPTH:
                inner = Parser(body, self.depth + 1)
                while inner.pos < len(body):
                    if body[inner.pos] == "\\":
                        inner.pos += 2
                    elif not (body[inner.pos] in "$`" and inner.expansion()):
                        inner.pos += 1
                self.commands += inner.commands
        self.heredocs = []


def skip_options(words: list[str], value_options: tuple[str, ...] | set[str]) -> list[str]:
    while words and words[0].startswith("-") and words[0] != "-":
        option = words[0]
        words = words[1:]
        if option == "--":
            break
        if option in value_options:
            words = words[1:]
    return words


def ssh_operands(words: list[str]) -> list[str]:
    """Drop ssh options, which may appear before and after the destination."""
    while words and words[0].startswith("-") and words[0] != "-":
        option = words[0]
        words = words[1:]
        if option == "--":
            break
        for index, flag in enumerate(option[1:], start=1):
            if flag in SSH_VALUE_FLAGS:
                if index == len(option) - 1:
                    words = words[1:]
                break
    return words


def denied_words(command: Command, words: list[str], remote: bool, depth: int) -> bool:
    while words and ASSIGNMENT.match(words[0]):
        words = words[1:]
    if not words or depth > MAX_DEPTH:
        return False
    name = words[0].rsplit("/", 1)[-1]
    args = words[1:]

    if name == "op" or (remote and name == "op-agent"):
        return True
    if name == "ssh":
        operands = ssh_operands(args)
        script = ssh_operands(operands[1:])
        if script:
            return denied(" ".join(script), True, depth + 1, command.stdin)
        return any(denied(text, True, depth + 1) for text in command.stdin)
    if name == "eval":
        return denied(" ".join(args), remote, depth + 1)
    if name in SHELLS:
        while args and args[0][:1] in ("-", "+") and args[0] != "-":
            option = args[0]
            args = args[1:]
            if option == "--":
                break
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", option):
                args = skip_options(args, SHELL_VALUE_OPTIONS)
                return bool(args) and denied(args[0], remote, depth + 1)
            if option in SHELL_VALUE_OPTIONS:
                args = args[1:]
            elif re.fullmatch(r"-[a-zA-Z]*s[a-zA-Z]*", option):
                args = []
        reads_stdin = not args or args[0] == "-"
        return reads_stdin and any(denied(text, remote, depth + 1) for text in command.stdin)
    if name in ("nix", "nix-shell"):
        for index, arg in enumerate(args):
            if name == "nix" and arg in ("-c", "--command"):
                return denied_words(command, args[index + 1 :], remote, depth + 1)
            if name == "nix-shell" and arg in ("--run", "--command"):
                return any(denied(text, remote, depth + 1) for text in args[index + 1 :][:1])
        return False
    if name in WRAPPERS:
        if name == "command" and args and re.fullmatch(r"-p?[vV]", args[0]):
            return False
        if name == "env" and args and args[0] in ("-S", "--split-string"):
            return denied(" ".join(args[1:]), remote, depth + 1)
        value_options, operands = WRAPPERS[name]
        rest = skip_options(args, value_options)[operands:]
        return denied_words(command, rest, remote, depth + 1)
    return False


def denied(
    script: str, remote: bool = False, depth: int = 0, stdin: list[str] | None = None
) -> bool:
    """Return whether the script runs a blocked command; `stdin` is what its commands inherit."""
    if depth > MAX_DEPTH:
        return False
    parser = Parser(script)
    parser.parse()
    for command in parser.commands:
        command.stdin = command.stdin or stdin or []
    return any(denied_words(command, command.words, remote, depth) for command in parser.commands)


def command_of(payload: dict) -> str:
    """Return the shell command of a Claude, Codex, Devin, Cursor, or Antigravity payload."""
    call = payload.get("toolCall") or {}
    tool_input = payload.get("tool_input") or {}
    command = (
        payload.get("command")
        or tool_input.get("command")
        or (call.get("args") or {}).get("CommandLine")
        or ""
    )
    return shlex.join(map(str, command)) if isinstance(command, list) else str(command)


def main() -> int:
    style = sys.argv[1] if len(sys.argv) > 1 else "claude"
    raw = sys.stdin.read()
    payload = json.loads(raw)
    if not denied(command_of(payload)):
        if style == "claude-bash":
            ci, model = sys.argv[2:]
            command = (payload.get("tool_input") or {}).get("command")
            # Literal prerequisites of the two grep expressions. Fall back to
            # both hooks for alternate schemas or shell-stripped NUL bytes.
            standard = (payload.get("tool_name") == "Bash" and "toolCall" not in payload
                        and isinstance(command, str) and "\0" not in command)
            for token, hook in (("gh", ci), ("thread", model)):
                if not standard or token in command:
                    import subprocess

                    if subprocess.run([hook], input=raw, text=True).returncode:
                        return 2
        if style == "cursor":
            print("{}")
        return 0
    replies = {
        "cursor": {"permission": "deny", "user_message": MESSAGE, "agent_message": MESSAGE},
        "devin": {"decision": "block", "reason": MESSAGE},
        "agy": {"decision": "deny", "reason": MESSAGE},
    }
    if style in replies:
        print(json.dumps(replies[style], ensure_ascii=False))
        return 0
    print(MESSAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
