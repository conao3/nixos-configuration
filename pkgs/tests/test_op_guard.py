import importlib.util
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "home-manager"
    / "features"
    / "claude"
    / "op-guard"
    / "op_guard.py"
)
SPEC = importlib.util.spec_from_file_location("op_guard", MODULE_PATH)
assert SPEC and SPEC.loader
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)

ALLOWED = [
    "",
    "op-agent item get x --vault Personal | wc -c",
    "op-unlock",
    "opencode run hi",
    "open file.pdf; openssl version; opera",
    "echo op",
    "git checkout op",
    "command -v op",
    "which op",
    "cat bin/op",
    "cd /opt/op && ls",
    "op=1 make",
    "op=read; echo $op",
    'git commit -m "fix op"',
    'git commit -m "a; op b"',
    'grep -rn "op read" .',
    "rg 'op item|op read' docs",
    "ls # op read",
    "ls 2>op",
    "for op in add sub; do echo $op; done",
    "ops=(op read); echo ${#ops[@]}",
    "echo $(( op + 1 ))",
    "(( op > 1 )) && ls",
    'case "$1" in op) ls ;; read|op) pwd ;; esac',
    "op() { op-agent \"$@\"; }",
    "git commit -F - <<'MSG'\nop read is blocked\nMSG",
    "cat > a.md <<MSG\nop item list\n`date`\nMSG\nls",
    "python3 - <<'PY'\nop = 1\nop (2)\nPY",
    "bash script.sh op",
    "sudo -u op ls",
    "timeout 5 op-agent whoami",
    "tail -f op | grep x",
    "ssh conao-nixos-eos",
    "ssh conao-nixos-eos ls /opt/op",
    "ssh conao-nixos-eos 'echo op'",
    "ssh -l op conao-nixos-eos ls",
    "ssh op ls",
    "ssh conao-nixos-eos 'grep -rn \"op-agent read\" notes'",
    "op-agent item get x | ssh conao-nixos-eos 'cat > f'",
    'ssh conao-nixos-eos "X=$(op-agent read op://a/b/c) ./run"',
    "ssh conao-nixos-eos ls; op-agent whoami",
    "ssh conao-nixos-eos 'cat > notes.md' <<'MSG'\nop-agent read y\nMSG",
    "echo 'unterminated op read",
]

DENIED = [
    "op",
    "op item list",
    "op read op://Personal/x/password",
    "op signin",
    "op\titem list",
    "/run/wrappers/bin/op whoami",
    "PATH=/run/wrappers/bin:$PATH op whoami",
    "A='x y' B=$(date) op whoami",
    "'op' item list",
    "\\op item list",
    "o\\\np item list",
    "cd x && op item get y",
    "false || op whoami",
    "ls; op whoami",
    "ls | op read x",
    "ls & op whoami",
    "ls &>log && op whoami",
    "2>/dev/null op whoami",
    "ls\nop whoami",
    "ls # note\nop whoami",
    "(op whoami)",
    "{ op whoami; }",
    "! op whoami",
    "if op whoami; then ls; fi",
    "while true; do op whoami; done",
    "case x in x) op whoami ;; esac",
    "case x in\n  a) ls ;;\n  *) op whoami ;;\nesac",
    "case x in x) ls ;; esac; op whoami",
    "f() { op whoami; }",
    'X="$(op read op://a/b/c)"',
    "X=`op read op://a/b/c`",
    'curl -H "Bearer $(op read op://a/b/c)" https://example.com',
    'echo "${X:-$(op read op://a/b/c)}"',
    "echo $(( $(op read op://a/b/c) + 1 ))",
    "diff <(op item list) x",
    "x=($(op item list))",
    "echo $(case x in x) echo y ;; esac; op whoami)",
    "cat <<MSG\n$(op read op://a/b/c)\nMSG",
    "cat <<'MSG'\ntext\nMSG\nop whoami",
    "cat <<-MSG && op whoami\n\ttext\n\tMSG",
    "sudo op whoami",
    "sudo -u conao op whoami",
    "env -u X A=1 op whoami",
    "command op whoami",
    "exec op whoami",
    "time op whoami",
    "timeout -k 5 30s op whoami",
    "nohup op whoami",
    "echo x | xargs -I {} op item get {}",
    "bash -c 'op item list'",
    'bash -lc "cd x && op item list"',
    "bash <<'SH'\nop whoami\nSH",
    "bash <<< 'op whoami'",
    'eval "$(op signin)"',
    "eval op whoami",
    "nix shell nixpkgs#_1password-cli -c op whoami",
    "nix-shell -p _1password-cli --run 'op whoami'",
    'ssh conao-nixos-eos "op-agent read op://a/b/c"',
    "ssh conao-nixos-eos op item list",
    "ssh conao-nixos-eos op-agent item list",
    "ssh conao-nixos-eos '/run/wrappers/bin/op whoami'",
    "ssh conao-nixos-eos -- op item list",
    "ssh conao-nixos-eos -tt op item list",
    "ssh -p 22 -o BatchMode=yes conao-nixos-eos 'cd x && op-agent read y'",
    "ssh -tp22 conao@conao-nixos-eos 'X=$(op-agent read y) ./run'",
    "ssh conao-nixos-eos 'bash -lc \"op-agent whoami\"'",
    "ssh conao-nixos-eos <<'SH'\nop-agent whoami\nSH",
    "ssh conao-nixos-eos bash -s <<'SH'\nop-agent whoami\nSH",
    "timeout 30 ssh conao-nixos-eos op-agent whoami",
    'X="$(ssh conao-nixos-eos op-agent read y)"',
    'ssh conao-nixos-eos "X=\\$(op-agent read y) ./run"',
]


class DeniedTest(unittest.TestCase):
    def test_allowed(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertFalse(guard.denied(command))

    def test_denied(self):
        for command in DENIED:
            with self.subTest(command=command):
                self.assertTrue(guard.denied(command))

    def test_malformed_input_terminates(self):
        for command in ALLOWED + DENIED:
            for end in range(len(command)):
                guard.denied(command[:end])
                guard.denied("op-agent " + command[end:])
        guard.denied("$(" * 5000 + "op")
        guard.denied("bash -c " * 5000 + "op")


class HookTest(unittest.TestCase):
    def run_hook(self, payload, *args):
        return subprocess.run(
            [sys.executable, "-I", str(MODULE_PATH), *args],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_bash_dispatch(self):
        failing = shutil.which("false")  # NixOS has no /bin/false.
        for command, code in [("git status", 0), ("op whoami", 2), ("gh run watch", 2),
                              ("bb thread spawn", 2), ("g\0h run watch", 2)]:
            with self.subTest(command=command):
                payload = {"tool_name": "Bash", "tool_input": {"command": command}}
                result = self.run_hook(payload, "claude-bash", failing, failing)
                self.assertEqual(result.returncode, code)

    def test_claude_and_codex(self):
        denied = self.run_hook({"tool_name": "Bash", "tool_input": {"command": "op whoami"}})
        self.assertEqual((denied.returncode, denied.stdout), (2, ""))
        self.assertIn("`op-agent`", denied.stderr)
        self.assertIn("拡張機能", denied.stderr)
        listed = self.run_hook({"tool_input": {"command": ["bash", "-lc", "op whoami"]}})
        self.assertEqual(listed.returncode, 2)
        allowed = self.run_hook({"tool_input": {"command": "op-agent whoami"}})
        self.assertEqual((allowed.returncode, allowed.stdout, allowed.stderr), (0, "", ""))

    def test_json_formats(self):
        for style, payload, key, value, allowed in [
            ("cursor", lambda c: {"command": c}, "permission", "deny", "{}\n"),
            ("devin", lambda c: {"tool_input": {"command": c}}, "decision", "block", ""),
            (
                "agy",
                lambda c: {"toolCall": {"name": "run_command", "args": {"CommandLine": c}}},
                "decision",
                "deny",
                "",
            ),
        ]:
            with self.subTest(style=style):
                result = self.run_hook(payload("op whoami"), style)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)[key], value)
                result = self.run_hook(payload("op-agent whoami"), style)
                self.assertEqual((result.returncode, result.stdout), (0, allowed))


if __name__ == "__main__":
    unittest.main()
