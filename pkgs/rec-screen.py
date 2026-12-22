#!/usr/bin/env python3
"""Record X11 screen regions to AI-friendly MP4 files and copy the latest to clipboard."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from typing import Sequence

DEFAULT_OUT_DIR = pathlib.Path.home() / "Videos" / "screen-recordings"
DEFAULT_FPS = 15
DEFAULT_CRF = 25
DEFAULT_AUDIO_SOURCE = "@DEFAULT_SOURCE@"

GEMINI_VIDEO_LIMIT_BYTES = 20 * 1024 * 1024
T3_FILE_LIMIT_BYTES = 50 * 1024 * 1024

SUBCOMMANDS = frozenset({"start", "stop", "toggle", "copy-latest", "latest", "list", "sources"})
GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$")
XRANDR_CURRENT_RE = re.compile(r"current\s+(\d+)\s*x\s*(\d+)")


def default_out_dir() -> pathlib.Path:
    env_dir = os.environ.get("REC_SCREEN_DIR")
    if env_dir:
        return pathlib.Path(env_dir).expanduser()
    return DEFAULT_OUT_DIR


def state_file_path() -> pathlib.Path:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return pathlib.Path(runtime_dir) / "rec-screen.json"
    return pathlib.Path(f"/tmp/rec-screen-{os.getuid()}.json")


def parse_geometry(spec: str, *, allow_negative: bool = False) -> tuple[int, int, int, int]:
    match = GEOMETRY_RE.match(spec.strip())
    if not match:
        raise ValueError(f"invalid geometry {spec!r}: expected WxH+X+Y")
    width, height, x, y = (int(group) for group in match.groups())
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid geometry {spec!r}: width and height must be positive")
    if not allow_negative and (x < 0 or y < 0):
        raise ValueError(f"invalid geometry {spec!r}: x and y must be non-negative")
    return width, height, x, y


def clamp_geometry(
    geometry: tuple[int, int, int, int],
    screen: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    width, height, x, y = geometry
    screen_w, screen_h, _, _ = screen
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(screen_w, x + width)
    y1 = min(screen_h, y + height)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(
            f"selected geometry {width}x{height}+{x}+{y} lies outside screen {screen_w}x{screen_h}"
        )
    return x1 - x0, y1 - y0, x0, y0


def parse_xrandr_dimensions(output: str) -> tuple[int, int, int, int]:
    match = XRANDR_CURRENT_RE.search(output)
    if not match:
        raise RuntimeError("could not determine screen dimensions from xrandr")
    width, height = int(match.group(1)), int(match.group(2))
    return width, height, 0, 0


def format_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MiB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KiB"
    return f"{num_bytes} B"


def size_warning(num_bytes: int) -> str | None:
    if num_bytes > T3_FILE_LIMIT_BYTES:
        return (
            f"warning: {format_size(num_bytes)} exceeds T3 Code's 50 MiB attachment limit"
        )
    if num_bytes > GEMINI_VIDEO_LIMIT_BYTES:
        return (
            f"warning: {format_size(num_bytes)} exceeds Antigravity/Gemini's "
            "20 MiB native video limit"
        )
    return None


def next_output_path(out_dir: pathlib.Path, now: datetime | None = None) -> pathlib.Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    candidate = out_dir / f"{stamp}.mp4"
    if not candidate.exists():
        return candidate
    suffix = 1
    while True:
        candidate = out_dir / f"{stamp}-{suffix}.mp4"
        if not candidate.exists():
            return candidate
        suffix += 1


def find_recordings(out_dir: pathlib.Path) -> list[pathlib.Path]:
    if not out_dir.is_dir():
        return []
    files: list[tuple[int, str, pathlib.Path]] = []
    for entry in out_dir.iterdir():
        if entry.suffix.lower() != ".mp4" or not entry.is_file():
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if st.st_size <= 0:
            continue
        files.append((st.st_mtime_ns, entry.name, entry))
    files.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in files]


def find_latest_recording(out_dir: pathlib.Path) -> pathlib.Path | None:
    recordings = find_recordings(out_dir)
    return recordings[0] if recordings else None


def build_ffmpeg_command(
    *,
    display: str,
    geometry: tuple[int, int, int, int],
    output: pathlib.Path,
    fps: int = DEFAULT_FPS,
    crf: int = DEFAULT_CRF,
    audio_sources: Sequence[str] = (),
) -> list[str]:
    width, height, x, y = geometry
    gop = max(1, min(fps * 2, 30))
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-stats",
        "-n",
        "-f",
        "x11grab",
        "-framerate",
        str(fps),
        "-video_size",
        f"{width}x{height}",
        "-i",
        f"{display}+{x},{y}",
    ]
    sources = [src for src in audio_sources if src]
    for src in sources:
        cmd.extend(["-thread_queue_size", "1024", "-f", "pulse", "-i", src])
    cmd.extend(
        [
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-g",
            str(gop),
            "-movflags",
            "+faststart",
        ]
    )
    if not sources:
        cmd.append("-an")
    elif len(sources) == 1:
        cmd.extend(
            [
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-af",
                "aresample=48000:async=1:first_pts=0",
                "-c:a",
                "aac",
                "-ac",
                "1",
                "-b:a",
                "64k",
            ]
        )
    else:
        inputs_spec = "".join(f"[{idx}:a]" for idx in range(1, len(sources) + 1))
        filter_expr = (
            f"{inputs_spec}amix=inputs={len(sources)}:duration=longest:normalize=0,"
            "aresample=48000:async=1:first_pts=0[aout]"
        )
        cmd.extend(
            [
                "-filter_complex",
                filter_expr,
                "-map",
                "0:v:0",
                "-map",
                "[aout]",
                "-c:a",
                "aac",
                "-ac",
                "1",
                "-b:a",
                "64k",
            ]
        )
    cmd.append(str(output))
    return cmd


def x11_env(display: str | None) -> dict[str, str]:
    env = os.environ.copy()
    if display:
        env["DISPLAY"] = display
    return env


def notify(title: str, body: str = "", *, enabled: bool = True) -> None:
    if not enabled or shutil.which("notify-send") is None:
        return
    cmd = ["notify-send", "--app-name=rec-screen", "--expire-time=3000", title]
    if body:
        cmd.append(body)
    try:
        subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def copy_to_clipboard(
    path: pathlib.Path,
    *,
    as_path_text: bool = False,
    display: str | None = None,
) -> None:
    resolved = path.resolve()
    if as_path_text:
        target = "UTF8_STRING"
        payload = str(resolved).encode("utf-8")
    else:
        target = "text/uri-list"
        payload = f"{resolved.as_uri()}\r\n".encode("utf-8")

    # xclip forks a daemon that keeps stdout/stderr open, so redirect both to DEVNULL.
    proc = subprocess.Popen(
        ["xclip", "-selection", "clipboard", "-t", target],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=x11_env(display),
        close_fds=True,
    )
    assert proc.stdin is not None
    try:
        proc.stdin.write(payload)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    rc = proc.wait(timeout=5)
    if rc != 0:
        raise RuntimeError(f"xclip exited with status {rc}")


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def read_active_state(state_path: pathlib.Path) -> dict[str, object] | None:
    if not state_path.exists():
        return None
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state_path.unlink(missing_ok=True)
        return None
    ffmpeg_pid = data.get("ffmpeg_pid")
    if isinstance(ffmpeg_pid, int) and pid_alive(ffmpeg_pid):
        return data
    state_path.unlink(missing_ok=True)
    return None


def write_state(state_path: pathlib.Path, *, pid: int, ffmpeg_pid: int, output: pathlib.Path) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"pid": pid, "ffmpeg_pid": ffmpeg_pid, "path": str(output)}
    tmp_path = state_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    tmp_path.replace(state_path)


def select_region_slop(
    display: str,
    *,
    window_only: bool = False,
) -> tuple[int, int, int, int] | None:
    cmd = ["slop", "-q", "-f", "%wx%h+%x+%y"]
    if window_only:
        # High tolerance turns every click into a window-bounds selection without drag.
        cmd.extend(["-t", "999999"])
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=x11_env(display),
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None
    selected = parse_geometry(res.stdout.strip(), allow_negative=True)
    return clamp_geometry(selected, detect_full_screen(display))


def detect_default_monitor() -> str:
    res = subprocess.run(
        ["pactl", "get-default-sink"],
        capture_output=True,
        text=True,
        check=True,
    )
    sink = res.stdout.strip()
    if not sink:
        raise RuntimeError("could not determine default audio sink from pactl")
    return sink if sink.endswith(".monitor") else f"{sink}.monitor"


def resolve_audio_sources(args: argparse.Namespace) -> list[str]:
    sources: list[str] = []
    if args.system_audio_source:
        sources.append(args.system_audio_source)
    elif args.system_audio:
        sources.append(detect_default_monitor())
    if args.audio_source:
        sources.append(args.audio_source)
    elif args.audio:
        sources.append(DEFAULT_AUDIO_SOURCE)
    return sources


def run_sources() -> int:
    res = subprocess.run(["pactl", "list", "short", "sources"], check=False)
    return res.returncode


def detect_full_screen(display: str) -> tuple[int, int, int, int]:
    res = subprocess.run(
        ["xrandr", "--current"],
        capture_output=True,
        text=True,
        env=x11_env(display),
        check=True,
    )
    return parse_xrandr_dimensions(res.stdout)


def verify_recording_playable(path: pathlib.Path) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    if shutil.which("ffprobe") is None:
        return True
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name",
                "-of",
                "csv=p=0",
                str(path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0 and bool(res.stdout.strip())


def stop_active_recording(state_path: pathlib.Path, *, timeout: float = 10.0) -> int:
    state = read_active_state(state_path)
    if not state:
        print("rec-screen: no active recording", file=sys.stderr)
        return 1
    ffmpeg_pid = int(state["ffmpeg_pid"])
    owner_pid = state.get("pid")
    target_pid = (
        int(owner_pid)
        if isinstance(owner_pid, int) and pid_alive(owner_pid)
        else ffmpeg_pid
    )
    try:
        os.kill(target_pid, signal.SIGINT)
    except ProcessLookupError:
        state_path.unlink(missing_ok=True)
        return 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not state_path.exists() and not pid_alive(ffmpeg_pid):
            break
        time.sleep(0.1)
    if state.get("path"):
        print(state["path"])
    return 0


def run_start(args: argparse.Namespace, *, state_path: pathlib.Path | None = None) -> int:
    s_path = state_path or state_file_path()
    active = read_active_state(s_path)
    if active:
        print(
            f"rec-screen: already recording to {active.get('path')} (run `rec-screen stop`)",
            file=sys.stderr,
        )
        return 1

    display = args.display or os.environ.get("DISPLAY") or ":0"
    if args.geometry:
        geometry = parse_geometry(args.geometry)
    elif args.full:
        geometry = detect_full_screen(display)
    elif args.window:
        selected = select_region_slop(display, window_only=True)
        if selected is None:
            print("rec-screen: selection cancelled", file=sys.stderr)
            return 1
        geometry = selected
    else:
        selected = select_region_slop(display)
        if selected is None:
            print("rec-screen: selection cancelled", file=sys.stderr)
            return 1
        geometry = selected

    out_dir = pathlib.Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    output = next_output_path(out_dir)

    audio_sources = resolve_audio_sources(args)

    cmd = build_ffmpeg_command(
        display=display,
        geometry=geometry,
        output=output,
        fps=args.fps,
        crf=args.crf,
        audio_sources=audio_sources,
    )

    print(f"output: {output} (Ctrl-C or `rec-screen stop` to stop)")
    notify(
        "録画開始",
        f"{geometry[0]}x{geometry[1]} @ {args.fps}fps\n{output.name}",
        enabled=not args.no_notify,
    )

    # Isolate ffmpeg in its own session so terminal Ctrl-C only signals rec-screen;
    # forwarding more than one SIGINT causes ffmpeg to abort writing the MP4 trailer.
    proc = subprocess.Popen(
        cmd,
        env=x11_env(display),
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    write_state(s_path, pid=os.getpid(), ffmpeg_pid=proc.pid, output=output)

    stop_sent = False

    def _forward_stop(_signum: int, _frame: object) -> None:
        nonlocal stop_sent
        if stop_sent:
            return
        stop_sent = True
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass

    prev_int = signal.signal(signal.SIGINT, _forward_stop)
    prev_term = signal.signal(signal.SIGTERM, _forward_stop)
    try:
        rc = proc.wait()
    finally:
        signal.signal(signal.SIGINT, prev_int)
        signal.signal(signal.SIGTERM, prev_term)
        s_path.unlink(missing_ok=True)

    if rc not in (0, 255) or not verify_recording_playable(output):
        output.unlink(missing_ok=True)
        notify("録画失敗", f"invalid recording (ffmpeg status {rc})", enabled=not args.no_notify)
        print(
            f"rec-screen: recording failed or produced an unplayable file (ffmpeg status {rc})",
            file=sys.stderr,
        )
        return rc if rc != 0 else 1

    size_bytes = output.stat().st_size
    size_label = format_size(size_bytes)
    warn = size_warning(size_bytes)
    if warn:
        print(f"rec-screen: {warn}", file=sys.stderr)

    copied_note = ""
    if not args.no_copy:
        try:
            copy_to_clipboard(output, as_path_text=args.copy_path, display=display)
            kind = "path" if args.copy_path else "file"
            copied_note = f" (copied {kind} to clipboard)"
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"rec-screen: clipboard copy failed: {exc}", file=sys.stderr)

    print(f"saved: {output} ({size_label}){copied_note}")
    notify_body = f"{output.name} ({size_label})"
    if copied_note:
        notify_body += "\nクリップボードにコピーしました (Ctrl+V で添付)"
    if warn:
        notify_body += f"\n{warn}"
    notify("録画完了", notify_body, enabled=not args.no_notify)
    return 0


def run_copy_latest(args: argparse.Namespace) -> int:
    out_dir = pathlib.Path(args.out_dir).expanduser()
    latest = find_latest_recording(out_dir)
    if latest is None:
        print(f"rec-screen: no .mp4 recordings found in {out_dir}", file=sys.stderr)
        return 1
    display = args.display or os.environ.get("DISPLAY") or ":0"
    copy_to_clipboard(latest, as_path_text=args.copy_path, display=display)
    size_label = format_size(latest.stat().st_size)
    kind = "path" if args.copy_path else "file"
    print(f"copied ({kind}): {latest} ({size_label})")
    notify(
        "最新録画をコピー",
        f"{latest.name} ({size_label})",
        enabled=not args.no_notify,
    )
    return 0


def run_list(args: argparse.Namespace) -> int:
    out_dir = pathlib.Path(args.out_dir).expanduser()
    recordings = find_recordings(out_dir)
    if not recordings:
        print(f"rec-screen: no .mp4 recordings found in {out_dir}", file=sys.stderr)
        return 1
    for path in recordings[: args.limit]:
        size_label = format_size(path.stat().st_size)
        print(f"{size_label:>9}  {path}")
    return 0


def add_record_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-o",
        "--out-dir",
        default=str(default_out_dir()),
        help="output directory (default: $REC_SCREEN_DIR or ~/Videos/screen-recordings)",
    )
    parser.add_argument(
        "--fps",
        type=int,
        default=DEFAULT_FPS,
        help=f"frame rate (default: {DEFAULT_FPS}; use 30 for motion/jank debugging)",
    )
    parser.add_argument(
        "--crf",
        type=int,
        default=DEFAULT_CRF,
        help=f"x264 CRF quality (default: {DEFAULT_CRF})",
    )
    target_group = parser.add_mutually_exclusive_group()
    target_group.add_argument(
        "--full",
        action="store_true",
        help="capture full X11 screen instead of selecting a region with slop",
    )
    target_group.add_argument(
        "-w",
        "--window",
        action="store_true",
        help="click a window to automatically capture its rectangle (slop window mode)",
    )
    target_group.add_argument(
        "-g",
        "--geometry",
        help="capture explicit geometry WxH+X+Y (skips slop)",
    )
    parser.add_argument(
        "--audio",
        "--mic",
        dest="audio",
        action="store_true",
        help="include default microphone audio (mono AAC 64k)",
    )
    parser.add_argument(
        "--audio-source",
        help="PulseAudio/PipeWire microphone/audio source name (implies --audio)",
    )
    parser.add_argument(
        "--system-audio",
        action="store_true",
        help="include default output sink monitor audio (mono AAC 64k)",
    )
    parser.add_argument(
        "--system-audio-source",
        help="PulseAudio/PipeWire monitor source name (implies --system-audio)",
    )
    parser.add_argument(
        "--display",
        help="X11 display (default: $DISPLAY or :0)",
    )
    parser.add_argument(
        "--no-copy",
        action="store_true",
        help="do not copy the recorded file to clipboard",
    )
    parser.add_argument(
        "--copy-path",
        action="store_true",
        help="copy file path text instead of text/uri-list file attachment",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="disable desktop notifications",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rec-screen",
        description=(
            "Record X11 screen regions to AI-friendly MP4 files and copy the latest "
            "recording to the X11 clipboard for pasting into T3 Code."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="start recording (default when no subcommand)")
    add_record_options(p_start)

    p_toggle = sub.add_parser(
        "toggle",
        help="stop active recording if running, otherwise start a new recording",
    )
    add_record_options(p_toggle)

    sub.add_parser("stop", help="stop the active recording cleanly")

    p_copy = sub.add_parser(
        "copy-latest",
        aliases=["latest"],
        help="copy the most recent .mp4 in the output directory to clipboard",
    )
    p_copy.add_argument(
        "-o",
        "--out-dir",
        default=str(default_out_dir()),
        help="directory containing recordings",
    )
    p_copy.add_argument("--display", help="X11 display (default: $DISPLAY or :0)")
    p_copy.add_argument(
        "--copy-path",
        "--path",
        dest="copy_path",
        action="store_true",
        help="copy file path text instead of text/uri-list file attachment",
    )
    p_copy.add_argument("--no-notify", action="store_true", help="disable desktop notifications")

    p_list = sub.add_parser("list", help="list recent recordings (newest first)")
    p_list.add_argument(
        "-o",
        "--out-dir",
        default=str(default_out_dir()),
        help="directory containing recordings",
    )
    p_list.add_argument("-n", "--limit", type=int, default=10, help="max entries (default: 10)")

    sub.add_parser("sources", help="list PulseAudio/PipeWire audio sources (pactl)")

    return parser


def normalize_argv(argv: Sequence[str]) -> list[str]:
    args = list(argv)
    if not args:
        return ["start"]
    if args[0] in ("-h", "--help"):
        return args
    if args[0] in SUBCOMMANDS:
        return args
    return ["start", *args]


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(normalize_argv(sys.argv[1:] if argv is None else argv))

    if args.command == "start":
        return run_start(args)
    if args.command == "toggle":
        s_path = state_file_path()
        if read_active_state(s_path):
            return stop_active_recording(s_path)
        return run_start(args, state_path=s_path)
    if args.command == "stop":
        return stop_active_recording(state_file_path())
    if args.command in ("copy-latest", "latest"):
        return run_copy_latest(args)
    if args.command == "list":
        return run_list(args)
    if args.command == "sources":
        return run_sources()
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
