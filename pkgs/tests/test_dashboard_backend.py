import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "dashboard" / "backend.py"
SPEC = importlib.util.spec_from_file_location("dashboard_backend", MODULE_PATH)
assert SPEC and SPEC.loader
backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backend)


class FileHelpersTest(unittest.TestCase):
    def test_safe_read_missing_and_invalid_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "proc-file"
            self.assertEqual(backend.safe_read(path), "-")
            path.write_bytes(b"  example\xff \n")
            self.assertEqual(backend.safe_read(path), "example\ufffd")

    def test_proc_link_missing_and_resolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "folder"
            folder.mkdir()
            link = Path(tmp) / "fixture"
            self.assertEqual(backend.proc_link(link), "-")
            link.symlink_to(folder, target_is_directory=True)
            self.assertEqual(backend.proc_link(link), str(folder.resolve()))
            folder.rmdir()
            self.assertEqual(backend.proc_link(link), "-")


class PortsTest(unittest.TestCase):
    def test_reads_ipv4_ipv6_and_ipv6_mapped_ipv4(self):
        fixture = (
            'tcp LISTEN 0 1 127.0.0.1:1234 0.0.0.0:* users:(("sample",pid=22,fd=3))\n'
            "udp UNCONN 0 0 [::]:2345 [::]:*\n"
            'tcp LISTEN 0 1 [::ffff:127.0.0.1]:3456 [::]:* users:(("gone",pid=99,fd=3))\n'
            "tcp LISTEN 0 1 invalid-endpoint [::]:*\n"
            "invalid short"
        )
        with (
            patch.object(
                backend.subprocess, "check_output", return_value=fixture
            ) as command,
            patch.object(backend, "proc_link", side_effect=["/fixture", "-"]) as link,
        ):
            snapshot = backend.ports_snapshot()
        self.assertTrue(snapshot["updatedAt"])
        self.assertEqual(
            snapshot["ports"],
            [
                {
                    "proto": "tcp",
                    "ipVersion": "ipv4",
                    "address": "127.0.0.1",
                    "port": "1234",
                    "process": "sample",
                    "pid": "22",
                    "cwd": "/fixture",
                },
                {
                    "proto": "udp",
                    "ipVersion": "ipv6",
                    "address": "[::]",
                    "port": "2345",
                    "process": "-",
                    "pid": "-",
                    "cwd": "-",
                },
                {
                    "proto": "tcp",
                    "ipVersion": "ipv6",
                    "address": "[::ffff:127.0.0.1]",
                    "port": "3456",
                    "process": "gone",
                    "pid": "99",
                    "cwd": "-",
                },
            ],
        )
        self.assertEqual(command.call_args.args[0], ["ss", "-lntupH"])
        self.assertEqual(
            [call.args[0] for call in link.call_args_list],
            ["/proc/22/cwd", "/proc/99/cwd"],
        )

    def test_failed_ss_returns_empty_snapshot(self):
        with patch.object(
            backend.subprocess, "check_output", side_effect=FileNotFoundError("ss")
        ):
            self.assertEqual(backend.ports_snapshot()["ports"], [])


class ProcessTest(unittest.TestCase):
    def test_process_details_and_mixed_port_sorting(self):
        ss = "\n".join(
            f'tcp LISTEN 0 1 127.0.0.1:{port} 0.0.0.0:* users:(("sample",pid={pid},fd=5))'
            for port, pid in (
                ("100", 12),
                ("2", 12),
                ("100", 12),
                ("*", 12),
                ("86", 124),
            )
        )
        with (
            patch.object(backend.os.path, "isdir", return_value=True),
            patch.object(backend, "proc_link", side_effect=["/fixture", "-"]),
            patch.object(
                backend,
                "safe_read",
                side_effect=["demo\0--example\0", "PPid:\t1\nUid:\t90\t90\n"],
            ),
            patch.object(backend.pwd, "getpwuid", side_effect=KeyError(90)),
            patch.object(
                backend.subprocess,
                "check_output",
                side_effect=["Wed Dec 16 19:00:00 2026 00:32\n", ss],
            ),
        ):
            self.assertEqual(
                backend.proc_detail("12"),
                {
                    "pid": "12",
                    "cwd": "/fixture",
                    "exe": "-",
                    "cmdline": "demo --example",
                    "ppid": "1",
                    "user": "90",
                    "elapsed": "00:32",
                    "startedAt": "Wed Dec 16 19:00:00 2026",
                    "otherListeningPorts": ["2", "100", "*"],
                },
            )

    def test_vanishing_process_and_empty_uid(self):
        with patch.object(backend.os.path, "isdir", return_value=False):
            self.assertIsNone(backend.proc_detail("12"))
        with (
            patch.object(backend.os.path, "isdir", return_value=True),
            patch.object(backend, "proc_link", return_value="-"),
            patch.object(backend, "safe_read", side_effect=["-", "Uid:\t\n"]),
            patch.object(
                backend.subprocess,
                "check_output",
                side_effect=subprocess.CalledProcessError(1, "fixture"),
            ),
        ):
            result = backend.proc_detail("12")
        self.assertEqual(
            (result["user"], result["elapsed"], result["otherListeningPorts"]),
            ("-", "-", []),
        )


class HandlerTest(unittest.TestCase):
    def get(self, url):
        handler = backend.Handler.__new__(backend.Handler)
        handler.path = url
        handler._write_json = Mock()
        handler.do_GET()
        return handler._write_json.call_args.args

    def test_routes_and_status_codes(self):
        with patch.object(
            backend, "ports_snapshot", return_value={"ports": []}
        ) as snapshot:
            self.assertEqual(
                self.get("/data/ports.json?fixture=1"), (200, {"ports": []})
            )
        snapshot.assert_called_once_with()
        self.assertEqual(
            self.get("/unknown"), (404, {"error": "not found", "path": "/unknown"})
        )
        with patch.object(
            backend, "proc_detail", side_effect=[None, {"pid": "12"}]
        ) as process:
            for bad in ("/process/", "/process/a", "/process/ignored/12", "/process/²"):
                self.assertEqual(self.get(bad), (400, {"error": "invalid pid"}))
            process.assert_not_called()
            self.assertEqual(
                self.get("/process/12"), (404, {"error": "process not found"})
            )
            self.assertEqual(self.get("/process/12?fixture=1"), (200, {"pid": "12"}))
        self.assertEqual(
            [call.args for call in process.call_args_list], [("12",), ("12",)]
        )

    def test_json_response_uses_byte_length_and_no_store(self):
        handler = backend.Handler.__new__(backend.Handler)
        handler.wfile = io.BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler._write_json(200, {"sample": "日本語"})
        data = handler.wfile.getvalue()
        handler.send_response.assert_called_once_with(200)
        handler.send_header.assert_any_call("Content-Length", str(len(data)))
        handler.send_header.assert_any_call(
            "Content-Type", "application/json; charset=utf-8"
        )
        handler.send_header.assert_any_call("Cache-Control", "no-store")
        handler.end_headers.assert_called_once_with()
        self.assertEqual(json.loads(data), {"sample": "日本語"})


if __name__ == "__main__":
    unittest.main()
