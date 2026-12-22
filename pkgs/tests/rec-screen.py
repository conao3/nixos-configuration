#!/usr/bin/env python3
"""Unit tests for rec-screen.py."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from unittest import mock

TOOL_PATH = pathlib.Path(__file__).resolve().parents[1] / "rec-screen.py"
SPEC = importlib.util.spec_from_file_location("rec_screen", TOOL_PATH)
assert SPEC is not None and SPEC.loader is not None
rs = importlib.util.module_from_spec(SPEC)
sys.modules["rec_screen"] = rs
SPEC.loader.exec_module(rs)


class GeometryAndParsingTests(unittest.TestCase):
    def test_parse_geometry_valid(self) -> None:
        self.assertEqual(rs.parse_geometry("1280x720+100+50"), (1280, 720, 100, 50))
        self.assertEqual(rs.parse_geometry("  801x603+0+0\n"), (801, 603, 0, 0))

    def test_parse_geometry_invalid(self) -> None:
        for bad in ("", "1280x720", "0x720+0+0", "1280x0+0+0", "1280x720+-1+0"):
            with self.assertRaises(ValueError):
                rs.parse_geometry(bad)

    def test_parse_xrandr_dimensions(self) -> None:
        sample = (
            "Screen 0: minimum 320 x 200, current 3840 x 2160, maximum 16384 x 16384\n"
            "eDP-1 connected primary 3840x2160+0+0\n"
        )
        self.assertEqual(rs.parse_xrandr_dimensions(sample), (3840, 2160, 0, 0))

    def test_parse_geometry_negative_when_allowed(self) -> None:
        self.assertEqual(
            rs.parse_geometry("1928x1088+-4+-4", allow_negative=True),
            (1928, 1088, -4, -4),
        )

    def test_clamp_geometry(self) -> None:
        screen = (1920, 1080, 0, 0)
        self.assertEqual(rs.clamp_geometry((800, 600, 100, 50), screen), (800, 600, 100, 50))
        self.assertEqual(rs.clamp_geometry((1928, 1088, -4, -4), screen), (1920, 1080, 0, 0))
        self.assertEqual(rs.clamp_geometry((1000, 800, 1200, 500), screen), (720, 580, 1200, 500))
        with self.assertRaises(ValueError):
            rs.clamp_geometry((100, 100, 2000, 2000), screen)

    def test_select_window_slop_uses_window_mode_and_clamps(self) -> None:
        fake_res = mock.Mock(returncode=0, stdout="1928x1088+-4+-4\n")
        with (
            mock.patch("subprocess.run", return_value=fake_res) as run_mock,
            mock.patch.object(rs, "detect_full_screen", return_value=(1920, 1080, 0, 0)),
        ):
            geom = rs.select_region_slop(":0", window_only=True)
        self.assertEqual(geom, (1920, 1080, 0, 0))
        cmd = run_mock.call_args.args[0]
        self.assertIn("-t", cmd)
        self.assertIn("999999", cmd)

    def test_window_and_full_are_mutually_exclusive(self) -> None:
        parser = rs.build_parser()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["start", "--window", "--full"])

    def test_normalize_argv(self) -> None:
        self.assertEqual(rs.normalize_argv([]), ["start"])
        self.assertEqual(rs.normalize_argv(["--fps", "30"]), ["start", "--fps", "30"])
        self.assertEqual(rs.normalize_argv(["--help"]), ["--help"])
        self.assertEqual(rs.normalize_argv(["copy-latest"]), ["copy-latest"])
        self.assertEqual(rs.normalize_argv(["latest", "--path"]), ["latest", "--path"])
        self.assertEqual(rs.normalize_argv(["toggle", "--full"]), ["toggle", "--full"])
        self.assertEqual(rs.normalize_argv(["sources"]), ["sources"])
        self.assertEqual(rs.normalize_argv(["--system-audio"]), ["start", "--system-audio"])


class FfmpegCommandTests(unittest.TestCase):
    def test_default_command_silent_ai_friendly(self) -> None:
        out = pathlib.Path("/tmp/20261221-124500.mp4")
        cmd = rs.build_ffmpeg_command(
            display=":0",
            geometry=(1281, 721, 10, 20),
            output=out,
        )
        self.assertIn("x11grab", cmd)
        self.assertIn(":0+10,20", cmd)
        self.assertIn("1281x721", cmd)
        self.assertIn("scale=trunc(iw/2)*2:trunc(ih/2)*2", cmd)
        self.assertIn("yuv420p", cmd)
        self.assertIn("+faststart", cmd)
        self.assertIn("-an", cmd)
        self.assertNotIn("pulse", cmd)
        self.assertEqual(cmd[cmd.index("-g") + 1], "30")
        self.assertEqual(cmd[-1], str(out))

    def test_command_with_audio_and_30fps(self) -> None:
        out = pathlib.Path("/tmp/rec.mp4")
        cmd = rs.build_ffmpeg_command(
            display=":0.0",
            geometry=(1920, 1080, 0, 0),
            output=out,
            fps=30,
            crf=24,
            audio_sources=["@DEFAULT_SOURCE@"],
        )
        self.assertIn("pulse", cmd)
        self.assertIn("@DEFAULT_SOURCE@", cmd)
        self.assertIn("aac", cmd)
        self.assertIn("-af", cmd)
        self.assertNotIn("-filter_complex", cmd)
        self.assertNotIn("-an", cmd)
        self.assertEqual(cmd[cmd.index("-framerate") + 1], "30")
        self.assertEqual(cmd[cmd.index("-g") + 1], "30")
        self.assertEqual(cmd[cmd.index("-crf") + 1], "24")

    def test_command_with_system_and_mic_mixes_audio(self) -> None:
        out = pathlib.Path("/tmp/rec.mp4")
        cmd = rs.build_ffmpeg_command(
            display=":0",
            geometry=(1280, 720, 0, 0),
            output=out,
            audio_sources=["alsa_output.default.monitor", "@DEFAULT_SOURCE@"],
        )
        self.assertEqual(cmd.count("pulse"), 2)
        self.assertIn("alsa_output.default.monitor", cmd)
        self.assertIn("@DEFAULT_SOURCE@", cmd)
        self.assertIn("-filter_complex", cmd)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("[1:a][2:a]amix=inputs=2:duration=longest:normalize=0", fc)
        self.assertIn("[aout]", cmd)
        self.assertNotIn("-an", cmd)

    def test_detect_default_monitor(self) -> None:
        fake = mock.Mock(stdout="alsa_output.pci-0000_00_1f.3.analog-stereo\n")
        with mock.patch("subprocess.run", return_value=fake):
            self.assertEqual(
                rs.detect_default_monitor(),
                "alsa_output.pci-0000_00_1f.3.analog-stereo.monitor",
            )
        already = mock.Mock(stdout="sink.monitor\n")
        with mock.patch("subprocess.run", return_value=already):
            self.assertEqual(rs.detect_default_monitor(), "sink.monitor")
        empty = mock.Mock(stdout="   \n")
        with mock.patch("subprocess.run", return_value=empty):
            with self.assertRaises(RuntimeError):
                rs.detect_default_monitor()

    def test_resolve_audio_sources(self) -> None:
        parser = rs.build_parser()
        with mock.patch.object(rs, "detect_default_monitor", return_value="sink0.monitor"):
            self.assertEqual(rs.resolve_audio_sources(parser.parse_args(["start"])), [])
            self.assertEqual(
                rs.resolve_audio_sources(parser.parse_args(["start", "--system-audio"])),
                ["sink0.monitor"],
            )
            self.assertEqual(
                rs.resolve_audio_sources(parser.parse_args(["start", "--mic"])),
                ["@DEFAULT_SOURCE@"],
            )
            self.assertEqual(
                rs.resolve_audio_sources(
                    parser.parse_args(["start", "--system-audio", "--audio"])
                ),
                ["sink0.monitor", "@DEFAULT_SOURCE@"],
            )
            self.assertEqual(
                rs.resolve_audio_sources(
                    parser.parse_args(
                        ["start", "--system-audio-source", "custom.monitor", "--audio-source", "mic1"]
                    )
                ),
                ["custom.monitor", "mic1"],
            )


class RecordingFolderTests(unittest.TestCase):
    def test_next_output_path_handles_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp)
            ts = datetime(2026, 12, 21, 12, 45, 0)
            p1 = rs.next_output_path(out_dir, now=ts)
            self.assertEqual(p1.name, "20261221-124500.mp4")
            p1.write_bytes(b"a")
            p2 = rs.next_output_path(out_dir, now=ts)
            self.assertEqual(p2.name, "20261221-124500-1.mp4")

    def test_find_latest_recording_ignores_empty_and_non_mp4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp)
            old = out_dir / "20261221-120000.mp4"
            newest = out_dir / "20261221-120100.mp4"
            empty = out_dir / "20261221-120200.mp4"
            other = out_dir / "20261221-120300.txt"
            old.write_bytes(b"111")
            newest.write_bytes(b"222")
            empty.write_bytes(b"")
            other.write_bytes(b"333")
            os.utime(old, (1_000, 1_000))
            os.utime(newest, (2_000, 2_000))
            os.utime(empty, (3_000, 3_000))
            os.utime(other, (4_000, 4_000))

            self.assertEqual(rs.find_latest_recording(out_dir), newest)
            self.assertEqual(rs.find_recordings(out_dir), [newest, old])

    def test_size_warning_thresholds(self) -> None:
        self.assertIsNone(rs.size_warning(5 * 1024 * 1024))
        self.assertIsNone(rs.size_warning(20 * 1024 * 1024))
        self.assertIn("20 MiB", rs.size_warning(21 * 1024 * 1024) or "")
        self.assertIn("50 MiB", rs.size_warning(51 * 1024 * 1024) or "")


class ClipboardAndWorkflowTests(unittest.TestCase):
    def test_copy_to_clipboard_uri_list_and_path_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = pathlib.Path(tmp) / "clip 1.mp4"
            clip.write_bytes(b"mp4data")

            written: list[bytes] = []

            class FakeProc:
                def __init__(self) -> None:
                    self.stdin = io.BytesIO()
                    orig_close = self.stdin.close

                    def _capture_close() -> None:
                        written.append(self.stdin.getvalue())
                        orig_close()

                    self.stdin.close = _capture_close  # type: ignore[method-assign]

                def wait(self, timeout: float | None = None) -> int:
                    return 0

            with mock.patch("subprocess.Popen", side_effect=lambda *a, **kw: FakeProc()) as popen:
                rs.copy_to_clipboard(clip, as_path_text=False, display=":0")
                args = popen.call_args.args[0]
                self.assertEqual(args, ["xclip", "-selection", "clipboard", "-t", "text/uri-list"])
                self.assertEqual(written[-1], f"{clip.resolve().as_uri()}\r\n".encode("utf-8"))

                rs.copy_to_clipboard(clip, as_path_text=True, display=":0")
                args = popen.call_args.args[0]
                self.assertEqual(args, ["xclip", "-selection", "clipboard", "-t", "UTF8_STRING"])
                self.assertEqual(written[-1], str(clip.resolve()).encode("utf-8"))

    def test_copy_latest_cli_copies_newest_recording(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp)
            f1 = out_dir / "20261221-120000.mp4"
            f2 = out_dir / "20261221-120500.mp4"
            f1.write_bytes(b"a" * 2048)
            f2.write_bytes(b"b" * 4096)
            os.utime(f1, (1_000, 1_000))
            os.utime(f2, (2_000, 2_000))

            buf = io.StringIO()
            with (
                mock.patch.object(rs, "copy_to_clipboard") as copy_mock,
                mock.patch.object(rs, "notify"),
                redirect_stdout(buf),
            ):
                rc = rs.main(["copy-latest", "-o", str(out_dir), "--no-notify"])
            self.assertEqual(rc, 0)
            copy_mock.assert_called_once_with(f2, as_path_text=False, display=mock.ANY)
            self.assertIn(str(f2), buf.getvalue())

    def test_start_records_and_copies_to_clipboard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            out_dir = tmp_path / "recs"
            state_path = tmp_path / "rec-screen.json"

            created: list[dict[str, object]] = []

            class FakeFfmpeg:
                pid = 424242

                def __init__(self, cmd: list[str], **kw: object) -> None:
                    self.cmd = cmd
                    self.output = pathlib.Path(cmd[-1])
                    self.signals: list[int] = []
                    created.append({"kwargs": kw, "proc": self})

                def poll(self) -> int | None:
                    return None

                def send_signal(self, sig: int) -> None:
                    self.signals.append(sig)

                def wait(self) -> int:
                    # Simulate repeated Ctrl-C signals while finalizing; ffmpeg must get only one.
                    os.kill(os.getpid(), rs.signal.SIGINT)
                    os.kill(os.getpid(), rs.signal.SIGINT)
                    self.output.write_bytes(b"fake-mp4-bytes" * 100)
                    return 255

            buf = io.StringIO()
            with (
                mock.patch("subprocess.Popen", side_effect=FakeFfmpeg),
                mock.patch.object(rs, "verify_recording_playable", return_value=True),
                mock.patch.object(rs, "copy_to_clipboard") as copy_mock,
                mock.patch.object(rs, "notify"),
                mock.patch.object(rs, "state_file_path", return_value=state_path),
                redirect_stdout(buf),
            ):
                rc = rs.main(
                    [
                        "start",
                        "-o",
                        str(out_dir),
                        "-g",
                        "800x600+0+0",
                        "--no-notify",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(created[0]["kwargs"].get("start_new_session"), True)  # type: ignore[union-attr]
            self.assertEqual(created[0]["kwargs"].get("stdin"), rs.subprocess.DEVNULL)  # type: ignore[union-attr]
            self.assertEqual(created[0]["proc"].signals, [rs.signal.SIGINT])  # type: ignore[union-attr]
            self.assertFalse(state_path.exists())
            saved = rs.find_latest_recording(out_dir)
            self.assertIsNotNone(saved)
            copy_mock.assert_called_once_with(saved, as_path_text=False, display=mock.ANY)
            self.assertIn("copied file to clipboard", buf.getvalue())

    def test_unplayable_recording_is_removed_and_not_copied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            out_dir = tmp_path / "recs"
            state_path = tmp_path / "rec-screen.json"

            class BrokenFfmpeg:
                pid = 424243

                def __init__(self, cmd: list[str], **_kw: object) -> None:
                    self.output = pathlib.Path(cmd[-1])

                def poll(self) -> int | None:
                    return 0

                def wait(self) -> int:
                    # 48-byte truncated ftyp header without moov atom.
                    self.output.write_bytes(b"\x00" * 48)
                    return 255

            with (
                mock.patch("subprocess.Popen", side_effect=BrokenFfmpeg),
                mock.patch.object(rs, "verify_recording_playable", return_value=False),
                mock.patch.object(rs, "copy_to_clipboard") as copy_mock,
                mock.patch.object(rs, "notify"),
                mock.patch.object(rs, "state_file_path", return_value=state_path),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                rc = rs.main(
                    ["start", "-o", str(out_dir), "-g", "800x600+0+0", "--no-notify"]
                )
            self.assertNotEqual(rc, 0)
            copy_mock.assert_not_called()
            self.assertEqual(list(out_dir.glob("*.mp4")), [])

    def test_stale_state_file_is_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / "rec-screen.json"
            state_path.write_text(
                json.dumps({"pid": 1, "ffmpeg_pid": 99999999, "path": "/tmp/x.mp4"}),
                encoding="utf-8",
            )
            with mock.patch.object(rs, "pid_alive", return_value=False):
                self.assertIsNone(rs.read_active_state(state_path))
            self.assertFalse(state_path.exists())


if __name__ == "__main__":
    unittest.main()
