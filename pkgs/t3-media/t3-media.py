#!/usr/bin/env python3
"""Cross-provider media generation and local processing CLI + stdio MCP server.

Zero external dependencies (Python 3 standard library only). Uses Vercel AI Gateway
(~/.config/[REDACTED-APP]/ai-gateway.key) for voice/TTS, sound effects, music, image
generation, and audio transcription, plus local ffmpeg/ImageMagick/speak for
zero-cost audio mixing, image post-processing, and offline TTS.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from typing import Any

sys.dont_write_bytecode = True

SERVER_NAME = "media-tools"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
}

GATEWAY_BASE_URL = "https://ai-gateway.vercel.sh"
GATEWAY_PROTOCOL_VERSION = "0.0.1"
DEFAULT_KEY_FILE = pathlib.Path("~/.config/[REDACTED-APP]/ai-gateway.key")
ELEVENLABS_BASE_URL = "https://api.elevenlabs.io"
DEFAULT_ELEVENLABS_KEY_FILE = pathlib.Path("~/.config/elevenlabs/gen-api-key")
FISH_AUDIO_BASE_URL = "https://api.fish.audio"
DEFAULT_FISH_AUDIO_KEY_FILE = pathlib.Path("~/.config/fish-audio/gen-api-key")

VOICE_PRESETS: dict[str, str] = {
    "free": "fish-audio/s3-pro-free",
    "fast": "microsoft/mai-voice-2.1-flash",
    "natural": "google/gemini-3.8-flash-lite-tts",
    "expressive": "elevenlabs/eleven-v3",
    "fish": "fish-audio/s3-pro-free",
    "local": "local/piper",
}
DEFAULT_ELEVENLABS_VOICE = "cgSgspJ2msm6clMCkdW9"
ELEVENLABS_DIRECT_TTS_MODELS: dict[str, str] = {
    "elevenlabs/eleven-v3": "eleven_v3",
    "elevenlabs/eleven-v4": "eleven_v4",
    "elevenlabs/eleven-v4-turbo": "eleven_v4_turbo",
    "elevenlabs/eleven-multilingual-v2": "eleven_multilingual_v2",
    "elevenlabs/eleven-flash-v2.5": "eleven_flash_v2_5",
}
FALLBACK_HTTP_CODES = {401, 402, 403, 429, 500, 502, 503, 504}

IMAGE_PRESETS: dict[str, str] = {
    "auto": "sub/auto",
    "nanobanana": "sub/agy-nanobanana",
    "codex": "sub/codex-imagegen",
    "gateway-fast": "bfl/flux-2-klein-4b",
    "gateway-quality": "bfl/flux-3.1-image",
    "gateway-vector": "recraft/recraft-v4.1-pro",
    "gateway-gpt": "openai/gpt-image-2.6-sunburst",
}
SUB_IMAGE_TIMEOUT = 180.0

SFX_DEFAULT_MODEL = "elevenlabs/sound-effects-v2"
MUSIC_DEFAULT_MODEL = "elevenlabs/music-v2.5"
TRANSCRIBE_DEFAULT_MODEL = "elevenlabs/scribe-v2"

MIN_SFX_SEC = 0.5
MAX_SFX_SEC = 22.0
MIN_MUSIC_SEC = 3.0
MAX_MUSIC_SEC = 120.0
DEFAULT_HTTP_TIMEOUT = 90.0


class MediaToolError(RuntimeError):
    """Domain error returned cleanly to CLI callers and MCP clients."""


class _FallbackEligibleError(RuntimeError):
    """Direct free-tier call failed due to quota, auth, or upstream error; safe to fall back."""


def _optional_key_from(env_var: str, path_env_var: str, default_path: pathlib.Path) -> str | None:
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return env_val
    raw_path = os.environ.get(path_env_var)
    key_path = pathlib.Path(raw_path).expanduser() if raw_path else default_path.expanduser()
    try:
        val = key_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return val or None


def _load_elevenlabs_key() -> str | None:
    return _optional_key_from("ELEVENLABS_API_KEY", "T3_MEDIA_ELEVENLABS_KEY_FILE", DEFAULT_ELEVENLABS_KEY_FILE)


def _load_fish_audio_key() -> str | None:
    return _optional_key_from("FISH_AUDIO_API_KEY", "T3_MEDIA_FISH_AUDIO_KEY_FILE", DEFAULT_FISH_AUDIO_KEY_FILE)


def _direct_post_bytes(
    url: str,
    *,
    headers: dict[str, str],
    body: bytes,
    provider_label: str,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> bytes:
    req_headers = {"User-Agent": f"{SERVER_NAME}/{SERVER_VERSION}", **headers}
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        if exc.code in FALLBACK_HTTP_CODES:
            raise _FallbackEligibleError(f"{provider_label} HTTP {exc.code}: {detail}") from exc
        raise MediaToolError(f"{provider_label} HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise _FallbackEligibleError(f"{provider_label} request failed: {exc}") from exc


def _elevenlabs_get_subscription(timeout: float = 15.0) -> dict[str, Any] | None:
    key = _load_elevenlabs_key()
    if not key:
        return None
    req = urllib.request.Request(
        f"{ELEVENLABS_BASE_URL}/v1/user/subscription",
        headers={"xi-api-key": key, "User-Agent": f"{SERVER_NAME}/{SERVER_VERSION}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        used = int(body.get("character_count") or 0)
        limit = int(body.get("character_limit") or 0)
        return {
            "tier": body.get("tier"),
            "character_count": used,
            "character_limit": limit,
            "remaining": max(0, limit - used),
            "next_reset_unix": body.get("next_character_count_reset_unix"),
        }
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        return None


def _encode_multipart(fields: dict[str, str], file_field: str, filename: str, content_type: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----T3MediaBoundary7f9c2a1e"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _gateway_key_path() -> pathlib.Path:
    override = os.environ.get("T3_MEDIA_GATEWAY_KEY_FILE")
    if override:
        return pathlib.Path(override).expanduser()
    return DEFAULT_KEY_FILE.expanduser()


def _load_gateway_key() -> str:
    env_key = os.environ.get("AI_GATEWAY_API_KEY", "").strip()
    if env_key:
        return env_key
    key_path = _gateway_key_path()
    try:
        key = key_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise MediaToolError(f"Gateway API key not readable at {key_path}: {exc}") from exc
    if not key:
        raise MediaToolError(f"Gateway API key file is empty: {key_path}")
    return key


def _gateway_post(
    endpoint_path: str,
    *,
    model: str,
    spec_header: str,
    payload: dict[str, Any],
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> dict[str, Any]:
    key = _load_gateway_key()
    url = f"{GATEWAY_BASE_URL}{endpoint_path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": f"{SERVER_NAME}/{SERVER_VERSION}",
            "ai-model-id": model,
            spec_header: "4",
            "ai-gateway-protocol-version": GATEWAY_PROTOCOL_VERSION,
            "ai-gateway-auth-method": "api-key",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise MediaToolError(f"Gateway HTTP {exc.code} for {model}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise MediaToolError(f"Gateway request failed for {model}: {exc}") from exc


def _gateway_get_credits(timeout: float = 15.0) -> dict[str, Any]:
    key = _load_gateway_key()
    req = urllib.request.Request(
        f"{GATEWAY_BASE_URL}/v1/credits",
        headers={
            "Authorization": f"Bearer {key}",
            "User-Agent": f"{SERVER_NAME}/{SERVER_VERSION}",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise MediaToolError(f"Gateway credits check failed: {exc}") from exc


def _extract_cost(body: dict[str, Any]) -> float | None:
    meta = body.get("providerMetadata")
    if not isinstance(meta, dict):
        return None
    gw = meta.get("gateway")
    if not isinstance(gw, dict):
        return None
    raw = gw.get("cost")
    if raw is None:
        return None
    try:
        return round(float(raw), 6)
    except (TypeError, ValueError):
        return None


def _atomic_write_bytes(path: pathlib.Path, data: bytes) -> pathlib.Path:
    dest = path.expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".t3-media-", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, dest)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return dest


def _detect_audio_ext(data: bytes) -> str:
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return ".mp3"
    if data[:4] == b"OggS":
        return ".ogg"
    if data[:4] == b"fLaC":
        return ".flac"
    return ".bin"


def _detect_image_ext(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".bin"


def _run_cmd(argv: list[str], *, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise MediaToolError(f"Required binary not found: {argv[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaToolError(f"Command timed out: {' '.join(argv[:3])}") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()[:500]
        raise MediaToolError(f"Command failed ({proc.returncode}): {argv[0]}: {err}")
    return proc


def _probe_audio_duration(path: pathlib.Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        return None
    try:
        return round(float(proc.stdout.strip()), 3)
    except ValueError:
        return None


def _probe_image_size(path: pathlib.Path) -> tuple[int | None, int | None]:
    magick = shutil.which("magick")
    if not magick:
        return None, None
    proc = subprocess.run(
        [magick, "identify", "-format", "%w %h", str(path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        return None, None
    parts = proc.stdout.strip().split()
    if len(parts) != 2:
        return None, None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None, None


def _write_audio_maybe_convert(data: bytes, output_path: pathlib.Path) -> pathlib.Path:
    target = output_path.expanduser().resolve()
    target_ext = target.suffix.lower() or ".mp3"
    actual_ext = _detect_audio_ext(data)
    if actual_ext == target_ext or actual_ext == ".bin" or target_ext not in (".mp3", ".wav", ".ogg", ".flac", ".m4a"):
        return _atomic_write_bytes(target, data)

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return _atomic_write_bytes(target, data)

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".t3-media-conv-", dir=str(target.parent)) as tmp_dir:
        src = pathlib.Path(tmp_dir) / f"src{actual_ext}"
        dst = pathlib.Path(tmp_dir) / f"dst{target_ext}"
        src.write_bytes(data)
        _run_cmd([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), str(dst)])
        os.chmod(dst, 0o644)
        os.replace(dst, target)
    return target


def _write_image_maybe_convert(data: bytes, output_path: pathlib.Path) -> pathlib.Path:
    target = output_path.expanduser().resolve()
    target_ext = target.suffix.lower() or ".png"
    norm_target = ".jpg" if target_ext == ".jpeg" else target_ext
    actual_ext = _detect_image_ext(data)
    if actual_ext == norm_target or actual_ext == ".bin" or norm_target not in (".png", ".jpg", ".webp"):
        return _atomic_write_bytes(target, data)

    magick = shutil.which("magick")
    if not magick:
        return _atomic_write_bytes(target, data)

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".t3-media-img-", dir=str(target.parent)) as tmp_dir:
        src = pathlib.Path(tmp_dir) / f"src{actual_ext}"
        dst = pathlib.Path(tmp_dir) / f"dst{norm_target}"
        src.write_bytes(data)
        _run_cmd([magick, str(src), str(dst)])
        os.chmod(dst, 0o644)
        os.replace(dst, target)
    return target


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/etc/profiles/per-user", "/run/current-system/sw/bin"):
        if prefix == "/etc/profiles/per-user":
            user = os.environ.get("USER") or pathlib.Path.home().name
            candidate = pathlib.Path(prefix) / user / "bin" / name
        else:
            candidate = pathlib.Path(prefix) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _run_agy_image_gen(
    *,
    prompt: str,
    dest_file: pathlib.Path,
    size: str | None = None,
    aspect_ratio: str | None = None,
    reference_images: list[str] | None = None,
) -> pathlib.Path:
    agy = _find_binary("agy.agent001")
    if not agy:
        raise _FallbackEligibleError("agy.agent001 is not available on PATH")
    specs: list[str] = []
    if aspect_ratio:
        specs.append(f"Aspect ratio: {aspect_ratio}.")
    elif size:
        specs.append(f"Target size: {size}.")
    if reference_images:
        refs = ", ".join(str(pathlib.Path(r).expanduser().resolve()) for r in reference_images)
        specs.append(f"Reference image(s) to inspect first: {refs}.")
    spec_line = (" " + " ".join(specs)) if specs else ""
    instruction = (
        "Invoke the image-generator subagent (Model: pro) to generate the requested image. "
        f"Prompt: {prompt}.{spec_line} "
        f"Copy the generated image file to {dest_file} and reply with only the final path."
    )
    try:
        proc = subprocess.run(
            [
                agy,
                "--dangerously-skip-permissions",
                "--mode",
                "auto",
                "--model",
                "gemini-4-neon",
                "--effort",
                "low",
                "--print-timeout",
                "150s",
                f"-p={instruction}",
            ],
            capture_output=True,
            text=True,
            timeout=SUB_IMAGE_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise _FallbackEligibleError(f"agy.agent001 timed out: {exc}") from exc
    if dest_file.is_file() and dest_file.stat().st_size > 0:
        return dest_file
    detail = (proc.stderr or proc.stdout).strip()[-400:]
    raise _FallbackEligibleError(f"agy.agent001 did not produce {dest_file.name} (rc={proc.returncode}): {detail}")


def _run_codex_image_gen(
    *,
    prompt: str,
    dest_file: pathlib.Path,
    size: str | None = None,
    aspect_ratio: str | None = None,
    reference_images: list[str] | None = None,
) -> pathlib.Path:
    codex = _find_binary("codex.agent001")
    if not codex:
        raise _FallbackEligibleError("codex.agent001 is not available on PATH")
    specs: list[str] = []
    if aspect_ratio:
        specs.append(f"Aspect ratio: {aspect_ratio}.")
    elif size:
        specs.append(f"Target size: {size}.")
    if reference_images:
        refs = ", ".join(str(pathlib.Path(r).expanduser().resolve()) for r in reference_images)
        specs.append(f"Inspect reference image(s) first: {refs}.")
    spec_line = (" " + " ".join(specs)) if specs else ""
    instruction = (
        "Use your built-in image_gen tool (do not use any external paid API or scripts) to generate the image. "
        f"Prompt: {prompt}.{spec_line} "
        f"Copy the generated PNG from $CODEX_HOME/generated_images to {dest_file} and reply with only the final path."
    )
    try:
        proc = subprocess.run(
            [
                codex,
                "exec",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "-c",
                "model_reasoning_effort=low",
                "-C",
                str(dest_file.parent),
                instruction,
            ],
            capture_output=True,
            text=True,
            timeout=SUB_IMAGE_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise _FallbackEligibleError(f"codex.agent001 timed out: {exc}") from exc
    if dest_file.is_file() and dest_file.stat().st_size > 0:
        return dest_file
    detail = (proc.stderr or proc.stdout).strip()[-400:]
    raise _FallbackEligibleError(f"codex.agent001 did not produce {dest_file.name} (rc={proc.returncode}): {detail}")


def generate_voice(
    *,
    text: str,
    output_path: str,
    preset: str = "free",
    model: str | None = None,
    voice: str | None = None,
    instructions: str | None = None,
    speed: float | None = None,
    output_format: str | None = None,
    allow_paid: bool = False,
) -> dict[str, Any]:
    if not text or not text.strip():
        raise MediaToolError("text must not be empty")
    if not output_path or not output_path.strip():
        raise MediaToolError("output_path must not be empty")

    if model:
        resolved_model = VOICE_PRESETS.get(model, model)
    else:
        if preset not in VOICE_PRESETS:
            raise MediaToolError(f"Unknown voice preset {preset!r}; choose from {', '.join(VOICE_PRESETS)}")
        resolved_model = VOICE_PRESETS[preset]

    if speed is not None and not (0.25 <= float(speed) <= 4.0):
        raise MediaToolError("speed must be between 0.25 and 4.0")

    dest = pathlib.Path(output_path)

    if resolved_model == "local/piper":
        speak = shutil.which("speak")
        if not speak:
            raise MediaToolError("Local TTS binary 'speak' is not available on PATH")
        dest_resolved = dest.expanduser().resolve()
        dest_resolved.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".t3-media-local-", dir=str(dest_resolved.parent)) as tmp_dir:
            wav_path = pathlib.Path(tmp_dir) / "out.wav"
            _run_cmd([speak, "-o", str(wav_path), text])
            audio_bytes = wav_path.read_bytes()
        saved = _write_audio_maybe_convert(audio_bytes, dest)
        return {
            "path": str(saved),
            "bytes": saved.stat().st_size,
            "duration_sec": _probe_audio_duration(saved),
            "model": resolved_model,
            "provider": "local-piper",
            "cost_usd": 0.0,
            "warnings": [],
        }

    fmt = output_format or dest.suffix.lstrip(".").lower() or "mp3"
    if fmt not in ("mp3", "wav"):
        fmt = "mp3"
    fallback_warnings: list[str] = []
    explicit_paid = model is not None or preset in ("fast", "natural")

    if resolved_model == "fish-audio/s3-pro-free" and not instructions:
        fa_key = _load_fish_audio_key()
        if fa_key:
            fa_payload: dict[str, Any] = {"text": text, "format": fmt}
            if voice:
                fa_payload["reference_id"] = voice
            if speed is not None:
                fa_payload["prosody"] = {"speed": float(speed)}
            try:
                audio_bytes = _direct_post_bytes(
                    f"{FISH_AUDIO_BASE_URL}/v1/tts",
                    headers={
                        "Authorization": f"Bearer {fa_key}",
                        "Content-Type": "application/json",
                        "model": "s3-pro-free",
                    },
                    body=json.dumps(fa_payload, ensure_ascii=False).encode("utf-8"),
                    provider_label="Fish Audio direct",
                )
                saved = _write_audio_maybe_convert(audio_bytes, dest)
                return {
                    "path": str(saved),
                    "bytes": saved.stat().st_size,
                    "duration_sec": _probe_audio_duration(saved),
                    "model": "fish-audio/s3-pro-free",
                    "provider": "fish-audio-direct",
                    "cost_usd": 0.0,
                    "warnings": [],
                }
            except _FallbackEligibleError as exc:
                fallback_warnings.append(f"Fish Audio direct failed: {exc}")
        if preset == "free":
            resolved_model = "elevenlabs/eleven-v3"
        else:
            resolved_model = "fish-audio/s2.1-pro"

    if resolved_model in ELEVENLABS_DIRECT_TTS_MODELS and not instructions:
        el_key = _load_elevenlabs_key()
        if el_key:
            chosen_voice = voice or DEFAULT_ELEVENLABS_VOICE
            el_payload: dict[str, Any] = {
                "text": text,
                "model_id": ELEVENLABS_DIRECT_TTS_MODELS[resolved_model],
            }
            if speed is not None:
                el_payload["voice_settings"] = {"speed": float(speed)}
            try:
                audio_bytes = _direct_post_bytes(
                    f"{ELEVENLABS_BASE_URL}/v1/text-to-speech/{chosen_voice}",
                    headers={
                        "xi-api-key": el_key,
                        "Content-Type": "application/json",
                        "Accept": "audio/mpeg",
                    },
                    body=json.dumps(el_payload, ensure_ascii=False).encode("utf-8"),
                    provider_label="ElevenLabs direct",
                )
                saved = _write_audio_maybe_convert(audio_bytes, dest)
                return {
                    "path": str(saved),
                    "bytes": saved.stat().st_size,
                    "duration_sec": _probe_audio_duration(saved),
                    "model": resolved_model,
                    "provider": "elevenlabs-direct",
                    "cost_usd": 0.0,
                    "warnings": fallback_warnings,
                }
            except _FallbackEligibleError as exc:
                fallback_warnings.append(f"ElevenLabs direct failed: {exc}")

    if not explicit_paid and not allow_paid:
        detail = "; ".join(fallback_warnings) if fallback_warnings else "No direct free-tier key configured"
        raise MediaToolError(
            f"Free direct TTS unavailable ({detail}). Pass allow_paid=true or preset='fast' to use Vercel AI Gateway."
        )

    if preset == "free" and resolved_model == "elevenlabs/eleven-v3":
        resolved_model = VOICE_PRESETS["fast"]

    payload: dict[str, Any] = {"text": text, "outputFormat": fmt}
    chosen_voice = voice
    if not chosen_voice and resolved_model.startswith("elevenlabs/"):
        chosen_voice = DEFAULT_ELEVENLABS_VOICE
    if chosen_voice:
        payload["voice"] = chosen_voice
    if instructions:
        payload["instructions"] = instructions
    if speed is not None:
        payload["speed"] = float(speed)

    body = _gateway_post(
        "/v4/ai/speech-model",
        model=resolved_model,
        spec_header="ai-speech-model-specification-version",
        payload=payload,
    )
    audio_b64 = body.get("audio")
    if not isinstance(audio_b64, str) or not audio_b64:
        raise MediaToolError(f"No audio returned by {resolved_model}")
    audio_bytes = base64.b64decode(audio_b64)
    saved = _write_audio_maybe_convert(audio_bytes, dest)
    return {
        "path": str(saved),
        "bytes": saved.stat().st_size,
        "duration_sec": _probe_audio_duration(saved),
        "model": resolved_model,
        "provider": "vercel-ai-gateway",
        "cost_usd": _extract_cost(body),
        "warnings": fallback_warnings + (body.get("warnings") or []),
    }


def generate_sfx(
    *,
    prompt: str,
    output_path: str,
    duration_sec: float = 2.0,
    prompt_influence: float | None = None,
    loop: bool = False,
    model: str = SFX_DEFAULT_MODEL,
    allow_paid: bool = False,
) -> dict[str, Any]:
    if not prompt or not prompt.strip():
        raise MediaToolError("prompt must not be empty")
    if not output_path or not output_path.strip():
        raise MediaToolError("output_path must not be empty")
    dur = float(duration_sec)
    if not (MIN_SFX_SEC <= dur <= MAX_SFX_SEC):
        raise MediaToolError(f"duration_sec must be between {MIN_SFX_SEC} and {MAX_SFX_SEC}")
    if prompt_influence is not None and not (0.0 <= float(prompt_influence) <= 1.0):
        raise MediaToolError("prompt_influence must be between 0.0 and 1.0")

    fallback_warnings: list[str] = []
    if model == SFX_DEFAULT_MODEL:
        el_key = _load_elevenlabs_key()
        if el_key:
            direct_payload: dict[str, Any] = {"text": prompt, "duration_seconds": dur}
            if prompt_influence is not None:
                direct_payload["prompt_influence"] = float(prompt_influence)
            if loop:
                direct_payload["loop"] = True
            try:
                audio_bytes = _direct_post_bytes(
                    f"{ELEVENLABS_BASE_URL}/v1/sound-generation",
                    headers={"xi-api-key": el_key, "Content-Type": "application/json"},
                    body=json.dumps(direct_payload, ensure_ascii=False).encode("utf-8"),
                    provider_label="ElevenLabs direct",
                )
                saved = _write_audio_maybe_convert(audio_bytes, pathlib.Path(output_path))
                return {
                    "path": str(saved),
                    "bytes": saved.stat().st_size,
                    "duration_sec": _probe_audio_duration(saved),
                    "model": model,
                    "provider": "elevenlabs-direct",
                    "cost_usd": 0.0,
                    "warnings": [],
                }
            except _FallbackEligibleError as exc:
                fallback_warnings.append(f"ElevenLabs direct failed: {exc}")

    if not allow_paid:
        detail = "; ".join(fallback_warnings) if fallback_warnings else "ElevenLabs free-tier key not configured"
        raise MediaToolError(
            f"Free direct SFX unavailable ({detail}). Pass allow_paid=true to fall back to Vercel AI Gateway."
        )

    el_opts: dict[str, Any] = {"durationSeconds": dur}
    if prompt_influence is not None:
        el_opts["promptInfluence"] = float(prompt_influence)
    if loop:
        el_opts["loop"] = True

    body = _gateway_post(
        "/v4/ai/speech-model",
        model=model,
        spec_header="ai-speech-model-specification-version",
        payload={"text": prompt, "providerOptions": {"elevenlabs": el_opts}},
    )
    audio_b64 = body.get("audio")
    if not isinstance(audio_b64, str) or not audio_b64:
        raise MediaToolError(f"No SFX audio returned by {model}")
    saved = _write_audio_maybe_convert(base64.b64decode(audio_b64), pathlib.Path(output_path))
    return {
        "path": str(saved),
        "bytes": saved.stat().st_size,
        "duration_sec": _probe_audio_duration(saved),
        "model": model,
        "provider": "vercel-ai-gateway",
        "cost_usd": _extract_cost(body),
        "warnings": fallback_warnings + (body.get("warnings") or []),
    }


def generate_music(
    *,
    prompt: str,
    output_path: str,
    duration_sec: float = 15.0,
    instrumental: bool = True,
    model: str = MUSIC_DEFAULT_MODEL,
    allow_paid: bool = False,
) -> dict[str, Any]:
    if not prompt or not prompt.strip():
        raise MediaToolError("prompt must not be empty")
    if not output_path or not output_path.strip():
        raise MediaToolError("output_path must not be empty")
    dur = float(duration_sec)
    if not (MIN_MUSIC_SEC <= dur <= MAX_MUSIC_SEC):
        raise MediaToolError(f"duration_sec must be between {MIN_MUSIC_SEC} and {MAX_MUSIC_SEC}")

    length_ms = int(round(dur * 1000))
    fallback_warnings: list[str] = []
    if model == MUSIC_DEFAULT_MODEL:
        el_key = _load_elevenlabs_key()
        if el_key:
            direct_payload: dict[str, Any] = {
                "prompt": prompt,
                "music_length_ms": length_ms,
                "force_instrumental": bool(instrumental),
            }
            try:
                audio_bytes = _direct_post_bytes(
                    f"{ELEVENLABS_BASE_URL}/v1/music",
                    headers={"xi-api-key": el_key, "Content-Type": "application/json"},
                    body=json.dumps(direct_payload, ensure_ascii=False).encode("utf-8"),
                    provider_label="ElevenLabs direct",
                    timeout=120.0,
                )
                saved = _write_audio_maybe_convert(audio_bytes, pathlib.Path(output_path))
                return {
                    "path": str(saved),
                    "bytes": saved.stat().st_size,
                    "duration_sec": _probe_audio_duration(saved),
                    "model": model,
                    "provider": "elevenlabs-direct",
                    "cost_usd": 0.0,
                    "warnings": [],
                }
            except _FallbackEligibleError as exc:
                fallback_warnings.append(f"ElevenLabs direct failed: {exc}")

    if not allow_paid:
        detail = "; ".join(fallback_warnings) if fallback_warnings else "ElevenLabs free-tier key not configured"
        raise MediaToolError(
            f"Free direct music unavailable ({detail}). Pass allow_paid=true to fall back to Vercel AI Gateway."
        )

    el_opts: dict[str, Any] = {
        "musicLengthMs": length_ms,
        "forceInstrumental": bool(instrumental),
    }
    body = _gateway_post(
        "/v4/ai/speech-model",
        model=model,
        spec_header="ai-speech-model-specification-version",
        payload={"text": prompt, "providerOptions": {"elevenlabs": el_opts}},
        timeout=120.0,
    )
    audio_b64 = body.get("audio")
    if not isinstance(audio_b64, str) or not audio_b64:
        raise MediaToolError(f"No music audio returned by {model}")
    saved = _write_audio_maybe_convert(base64.b64decode(audio_b64), pathlib.Path(output_path))
    return {
        "path": str(saved),
        "bytes": saved.stat().st_size,
        "duration_sec": _probe_audio_duration(saved),
        "model": model,
        "provider": "vercel-ai-gateway",
        "cost_usd": _extract_cost(body),
        "warnings": fallback_warnings + (body.get("warnings") or []),
    }


def generate_image(
    *,
    prompt: str,
    output_path: str,
    preset: str = "auto",
    model: str | None = None,
    size: str | None = "1024x1024",
    aspect_ratio: str | None = None,
    reference_images: list[str] | None = None,
    allow_paid: bool = False,
) -> dict[str, Any]:
    if not prompt or not prompt.strip():
        raise MediaToolError("prompt must not be empty")
    if not output_path or not output_path.strip():
        raise MediaToolError("output_path must not be empty")

    if model:
        resolved_model = IMAGE_PRESETS.get(model, model)
    else:
        if preset not in IMAGE_PRESETS:
            raise MediaToolError(f"Unknown image preset {preset!r}; choose from {', '.join(IMAGE_PRESETS)}")
        resolved_model = IMAGE_PRESETS[preset]

    dest = pathlib.Path(output_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fallback_warnings: list[str] = []

    if resolved_model.startswith("sub/"):
        sub_order: list[tuple[str, str, Any]]
        if resolved_model == "sub/agy-nanobanana":
            sub_order = [("antigravity-sub", "gemini-nano-banana-3", _run_agy_image_gen)]
        elif resolved_model == "sub/codex-imagegen":
            sub_order = [("codex-sub", "codex/image_gen", _run_codex_image_gen)]
        else:
            sub_order = [
                ("antigravity-sub", "gemini-nano-banana-3", _run_agy_image_gen),
                ("codex-sub", "codex/image_gen", _run_codex_image_gen),
            ]
        with tempfile.TemporaryDirectory(prefix=".t3-media-subimg-", dir=str(dest.parent)) as tmp_dir:
            for provider_name, model_name, runner in sub_order:
                raw_out = pathlib.Path(tmp_dir) / f"{provider_name}.png"
                try:
                    produced = runner(
                        prompt=prompt,
                        dest_file=raw_out,
                        size=size,
                        aspect_ratio=aspect_ratio,
                        reference_images=reference_images,
                    )
                    saved = _write_image_maybe_convert(produced.read_bytes(), dest)
                    width, height = _probe_image_size(saved)
                    return {
                        "path": str(saved),
                        "bytes": saved.stat().st_size,
                        "width": width,
                        "height": height,
                        "model": model_name,
                        "provider": provider_name,
                        "cost_usd": 0.0,
                        "warnings": fallback_warnings,
                    }
                except _FallbackEligibleError as exc:
                    fallback_warnings.append(f"{provider_name} failed: {exc}")

        if not allow_paid:
            raise MediaToolError(
                f"Subscription image generation failed ({'; '.join(fallback_warnings)}). "
                "Pass allow_paid=true or preset='gateway-fast' to use paid Vercel AI Gateway."
            )
        resolved_model = IMAGE_PRESETS["gateway-fast"]

    payload: dict[str, Any] = {"prompt": prompt, "n": 1}
    if aspect_ratio:
        payload["aspectRatio"] = aspect_ratio
    elif size:
        payload["size"] = size

    body = _gateway_post(
        "/v4/ai/image-model",
        model=resolved_model,
        spec_header="ai-image-model-specification-version",
        payload=payload,
        timeout=90.0,
    )
    images = body.get("images")
    if not isinstance(images, list) or not images or not isinstance(images[0], str):
        raise MediaToolError(f"No image returned by {resolved_model}")
    saved = _write_image_maybe_convert(base64.b64decode(images[0]), dest)
    width, height = _probe_image_size(saved)
    return {
        "path": str(saved),
        "bytes": saved.stat().st_size,
        "width": width,
        "height": height,
        "model": resolved_model,
        "provider": "vercel-ai-gateway",
        "cost_usd": _extract_cost(body),
        "warnings": fallback_warnings + (body.get("warnings") or []),
    }


def transcribe_audio(
    *,
    input_path: str,
    model: str = TRANSCRIBE_DEFAULT_MODEL,
    language: str | None = None,
    allow_paid: bool = False,
) -> dict[str, Any]:
    src = pathlib.Path(input_path).expanduser().resolve()
    if not src.is_file():
        raise MediaToolError(f"Audio file not found: {src}")
    data = src.read_bytes()
    media_type, _ = mimetypes.guess_type(str(src))
    if not media_type or not media_type.startswith("audio/"):
        ext = src.suffix.lower()
        media_type = {
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".m4a": "audio/mp4",
            ".ogg": "audio/ogg",
            ".flac": "audio/flac",
            ".webm": "audio/webm",
        }.get(ext, "audio/mpeg")

    fallback_warnings: list[str] = []
    if model == TRANSCRIBE_DEFAULT_MODEL:
        el_key = _load_elevenlabs_key()
        if el_key:
            fields = {"model_id": "scribe_v2"}
            if language:
                fields["language_code"] = language
            mp_body, mp_type = _encode_multipart(fields, "file", src.name, media_type, data)
            try:
                raw = _direct_post_bytes(
                    f"{ELEVENLABS_BASE_URL}/v1/speech-to-text",
                    headers={"xi-api-key": el_key, "Content-Type": mp_type},
                    body=mp_body,
                    provider_label="ElevenLabs direct",
                    timeout=90.0,
                )
                parsed = json.loads(raw.decode("utf-8"))
                return {
                    "text": parsed.get("text", ""),
                    "language": parsed.get("language_code"),
                    "duration_sec": _probe_audio_duration(src),
                    "segments": parsed.get("words") or [],
                    "model": model,
                    "provider": "elevenlabs-direct",
                    "cost_usd": 0.0,
                    "warnings": [],
                }
            except _FallbackEligibleError as exc:
                fallback_warnings.append(f"ElevenLabs direct failed: {exc}")

    if not allow_paid:
        detail = "; ".join(fallback_warnings) if fallback_warnings else "ElevenLabs free-tier key not configured"
        raise MediaToolError(
            f"Free direct transcription unavailable ({detail}). Pass allow_paid=true to fall back to Vercel AI Gateway."
        )

    payload: dict[str, Any] = {
        "audio": base64.b64encode(data).decode("ascii"),
        "mediaType": media_type,
    }
    if language:
        payload["providerOptions"] = {"elevenlabs": {"languageCode": language}}

    body = _gateway_post(
        "/v4/ai/transcription-model",
        model=model,
        spec_header="ai-transcription-model-specification-version",
        payload=payload,
        timeout=90.0,
    )
    return {
        "text": body.get("text", ""),
        "language": body.get("language"),
        "duration_sec": body.get("durationInSeconds") or _probe_audio_duration(src),
        "segments": body.get("segments") or [],
        "model": model,
        "provider": "vercel-ai-gateway",
        "cost_usd": _extract_cost(body),
        "warnings": fallback_warnings,
    }


def mix_audio(
    *,
    tracks: list[dict[str, Any]],
    output_path: str,
    duration_sec: float | None = None,
    normalize: bool = True,
) -> dict[str, Any]:
    if not tracks:
        raise MediaToolError("tracks must contain at least one audio track")
    if not output_path or not output_path.strip():
        raise MediaToolError("output_path must not be empty")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise MediaToolError("ffmpeg is not available on PATH")

    dest = pathlib.Path(output_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)

    argv: list[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    filter_parts: list[str] = []
    labels: list[str] = []

    for idx, track in enumerate(tracks):
        if not isinstance(track, dict) or not track.get("path"):
            raise MediaToolError(f"Track #{idx} must be an object with 'path'")
        src = pathlib.Path(str(track["path"])).expanduser().resolve()
        if not src.is_file():
            raise MediaToolError(f"Track #{idx} file not found: {src}")
        if track.get("loop"):
            argv.extend(["-stream_loop", "-1"])
        argv.extend(["-i", str(src)])

        chain: list[str] = ["aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"]
        volume = track.get("volume", 1.0)
        if volume is not None and float(volume) != 1.0:
            chain.append(f"volume={float(volume)}")
        fade_in = float(track.get("fade_in_sec") or 0.0)
        if fade_in > 0:
            chain.append(f"afade=t=in:st=0:d={fade_in}")
        fade_out = float(track.get("fade_out_sec") or 0.0)
        if fade_out > 0:
            track_dur = duration_sec or _probe_audio_duration(src)
            if track_dur and track_dur > fade_out:
                chain.append(f"afade=t=out:st={max(0.0, track_dur - fade_out):.3f}:d={fade_out}")
        delay_ms = int(round(float(track.get("delay_ms") or 0)))
        if delay_ms > 0:
            chain.append(f"adelay={delay_ms}|{delay_ms}")

        label = f"t{idx}"
        filter_parts.append(f"[{idx}:a]{','.join(chain)}[{label}]")
        labels.append(f"[{label}]")

    if len(labels) == 1:
        mix_label = "t0"
    else:
        mix_dur = "first" if any(t.get("loop") for t in tracks) and duration_sec is None else "longest"
        filter_parts.append(
            f"{''.join(labels)}amix=inputs={len(labels)}:duration={mix_dur}:dropout_transition=0:normalize=0[mixed]"
        )
        mix_label = "mixed"

    if normalize:
        filter_parts.append(f"[{mix_label}]loudnorm=I=-16:TP=-1.5:LRA=11[out]")
        final_label = "[out]"
    else:
        final_label = f"[{mix_label}]"

    argv.extend(["-filter_complex", ";".join(filter_parts), "-map", final_label])
    if duration_sec is not None:
        if float(duration_sec) <= 0:
            raise MediaToolError("duration_sec must be positive")
        argv.extend(["-t", str(float(duration_sec))])

    ext = dest.suffix.lower() or ".mp3"
    with tempfile.TemporaryDirectory(prefix=".t3-media-mix-", dir=str(dest.parent)) as tmp_dir:
        tmp_out = pathlib.Path(tmp_dir) / f"mix{ext}"
        _run_cmd(argv + [str(tmp_out)], timeout=180.0)
        os.chmod(tmp_out, 0o644)
        os.replace(tmp_out, dest)

    return {
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "duration_sec": _probe_audio_duration(dest),
        "track_count": len(tracks),
        "normalized": bool(normalize),
        "cost_usd": 0.0,
    }


def process_image(
    *,
    input_path: str,
    output_path: str,
    remove_bg: bool = False,
    fuzz_percent: float = 10.0,
    trim: bool = False,
    resize: str | None = None,
    pad_square: bool = False,
) -> dict[str, Any]:
    src = pathlib.Path(input_path).expanduser().resolve()
    if not src.is_file():
        raise MediaToolError(f"Input image not found: {src}")
    if not output_path or not output_path.strip():
        raise MediaToolError("output_path must not be empty")
    magick = shutil.which("magick")
    if not magick:
        raise MediaToolError("ImageMagick 'magick' is not available on PATH")

    dest = pathlib.Path(output_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    ext = dest.suffix.lower() or ".png"

    argv: list[str] = [magick, str(src)]
    if remove_bg:
        fuzz = max(0.0, min(100.0, float(fuzz_percent)))
        argv.extend([
            "-alpha",
            "set",
            "-bordercolor",
            "none",
            "-fuzz",
            f"{fuzz}%",
            "-fill",
            "none",
            "-draw",
            "color 0,0 floodfill",
        ])
    if trim:
        argv.extend(["-trim", "+repage"])
    if resize:
        argv.extend(["-resize", resize])
    if pad_square:
        argv.extend(["-background", "none", "-gravity", "center", "-extent", "%[fx:max(w,h)]x%[fx:max(w,h)]"])

    with tempfile.TemporaryDirectory(prefix=".t3-media-imgproc-", dir=str(dest.parent)) as tmp_dir:
        tmp_out = pathlib.Path(tmp_dir) / f"out{ext}"
        _run_cmd(argv + [str(tmp_out)], timeout=60.0)
        os.chmod(tmp_out, 0o644)
        os.replace(tmp_out, dest)

    width, height = _probe_image_size(dest)
    return {
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "width": width,
        "height": height,
        "cost_usd": 0.0,
    }


def list_media_capabilities(*, check_credits: bool = False) -> dict[str, Any]:
    key_path = _gateway_key_path()
    has_key = bool(os.environ.get("AI_GATEWAY_API_KEY", "").strip()) or (
        key_path.is_file() and key_path.stat().st_size > 0
    )
    has_el = _load_elevenlabs_key() is not None
    has_fish = _load_fish_audio_key() is not None
    binaries = {
        name: _find_binary(name) is not None
        for name in ("agy.agent001", "codex.agent001", "ffmpeg", "ffprobe", "magick", "sox", "speak", "cwire")
    }
    result: dict[str, Any] = {
        "elevenlabs_direct_ready": has_el,
        "fish_audio_direct_ready": has_fish,
        "gateway_key_ready": has_key,
        "binaries": binaries,
        "voice_presets": VOICE_PRESETS,
        "image_presets": IMAGE_PRESETS,
        "defaults": {
            "sfx_model": SFX_DEFAULT_MODEL,
            "music_model": MUSIC_DEFAULT_MODEL,
            "transcribe_model": TRANSCRIBE_DEFAULT_MODEL,
        },
        "delegate_classes": {
            "image-gen": "Free subscription Nano Banana (Antigravity) or Codex image_gen via delegate_task",
            "media-inspect": "Native multimodal audio/video/PDF/Office inspection via delegate_task",
            "deep-research": "Multi-source web investigation via delegate_task",
            "doc-office": "PDF/PPTX/XLSX/DOCX creation via delegate_task",
        },
    }
    if check_credits:
        if has_el:
            result["elevenlabs_free_quota"] = _elevenlabs_get_subscription()
        if has_key:
            result["credits"] = _gateway_get_credits()
    return result


MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "generate_voice",
        "description": (
            "Generate speech/voiceover audio (MP3/WAV), prioritizing free direct quotas before Vercel AI Gateway. "
            "Presets: 'free' (default: Fish Audio s3-pro-free $0 direct, Gateway fallback), "
            "'expressive' (ElevenLabs eleven-v3 direct 10k/mo free quota with [laughs]/[whispers] tags, Gateway fallback), "
            "'fast' (mai-voice-2.1-flash), 'natural' (gemini-3.8-flash-lite-tts), 'fish' (Fish Audio s3-pro-free), "
            "'local' (offline $0 English Piper)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to speak."},
                "output_path": {"type": "string", "description": "Destination audio path (.mp3 or .wav)."},
                "preset": {
                    "type": "string",
                    "enum": list(VOICE_PRESETS),
                    "default": "free",
                },
                "model": {"type": "string", "description": "Optional explicit gateway speech model ID."},
                "voice": {"type": "string", "description": "Optional provider voice name or ElevenLabs voice ID."},
                "instructions": {"type": "string", "description": "Optional speaking style guidance."},
                "speed": {"type": "number", "description": "Playback speed multiplier (0.25 to 4.0)."},
                "output_format": {"type": "string", "enum": ["mp3", "wav"]},
                "allow_paid": {
                    "type": "boolean",
                    "default": False,
                    "description": "Allow fallback to paid Vercel AI Gateway if free tiers fail.",
                },
            },
            "required": ["text", "output_path"],
        },
    },
    {
        "name": "generate_sfx",
        "description": (
            "Generate a sound effect (MP3/WAV) using ElevenLabs direct 10k/mo free quota ($0). "
            "Never spends paid Gateway credits unless allow_paid=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Sound effect description."},
                "output_path": {"type": "string", "description": "Destination audio path (.mp3 or .wav)."},
                "duration_sec": {
                    "type": "number",
                    "default": 2.0,
                    "description": "Duration in seconds (0.5 to 22.0).",
                },
                "prompt_influence": {
                    "type": "number",
                    "description": "Prompt adherence from 0.0 to 1.0.",
                },
                "loop": {"type": "boolean", "default": False, "description": "Generate seamlessly loopable SFX."},
                "allow_paid": {"type": "boolean", "default": False, "description": "Allow paid Gateway fallback."},
            },
            "required": ["prompt", "output_path"],
        },
    },
    {
        "name": "generate_music",
        "description": (
            "Generate a music or BGM track (MP3/WAV) using ElevenLabs direct 10k/mo free quota ($0, 3 to 120s). "
            "Instrumental by default. Never spends paid Gateway credits unless allow_paid=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Style, tempo, instruments, and mood description."},
                "output_path": {"type": "string", "description": "Destination audio path (.mp3 or .wav)."},
                "duration_sec": {
                    "type": "number",
                    "default": 15.0,
                    "description": "Track length in seconds (3.0 to 120.0).",
                },
                "instrumental": {
                    "type": "boolean",
                    "default": True,
                    "description": "Force instrumental track without vocals.",
                },
                "allow_paid": {"type": "boolean", "default": False, "description": "Allow paid Gateway fallback."},
            },
            "required": ["prompt", "output_path"],
        },
    },
    {
        "name": "generate_image",
        "description": (
            "Generate an image using existing subscriptions by default ($0 extra spend): "
            "preset 'auto' tries Antigravity Nano Banana (Google AI Ultra) then Codex image_gen (ChatGPT sub). "
            "Explicit paid presets ('gateway-fast', 'gateway-quality', 'gateway-vector', 'gateway-gpt') or "
            "allow_paid=true opt into Vercel AI Gateway."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Image generation prompt."},
                "output_path": {"type": "string", "description": "Destination image path (.png, .jpg, or .webp)."},
                "preset": {
                    "type": "string",
                    "enum": list(IMAGE_PRESETS),
                    "default": "auto",
                },
                "model": {"type": "string", "description": "Optional explicit model ID."},
                "size": {"type": "string", "default": "1024x1024", "description": "WxH image size."},
                "aspect_ratio": {"type": "string", "description": "Aspect ratio such as 16:9 or 1:1."},
                "reference_images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional local reference image paths for subscription generators.",
                },
                "allow_paid": {"type": "boolean", "default": False, "description": "Allow paid Gateway fallback."},
            },
            "required": ["prompt", "output_path"],
        },
    },
    {
        "name": "transcribe_audio",
        "description": (
            "Transcribe a local audio file via ElevenLabs Scribe v2 free quota ($0). "
            "Never spends paid Gateway credits unless allow_paid=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string", "description": "Path to local audio file."},
                "model": {"type": "string", "default": TRANSCRIBE_DEFAULT_MODEL},
                "language": {"type": "string", "description": "Optional ISO language code (e.g. ja, en)."},
                "allow_paid": {"type": "boolean", "default": False, "description": "Allow paid Gateway fallback."},
            },
            "required": ["input_path"],
        },
    },
    {
        "name": "mix_audio",
        "description": (
            "Mix and layer multiple local audio files (voiceover, SFX, BGM) at $0 cost with ffmpeg, "
            "supporting per-track delay, volume, fades, looping, and loudness normalization."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tracks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "delay_ms": {"type": "number", "default": 0},
                            "volume": {"type": "number", "default": 1.0},
                            "fade_in_sec": {"type": "number", "default": 0},
                            "fade_out_sec": {"type": "number", "default": 0},
                            "loop": {"type": "boolean", "default": False},
                        },
                        "required": ["path"],
                    },
                },
                "output_path": {"type": "string", "description": "Destination mixed audio path."},
                "duration_sec": {"type": "number", "description": "Optional output trim duration in seconds."},
                "normalize": {"type": "boolean", "default": True},
            },
            "required": ["tracks", "output_path"],
        },
    },
    {
        "name": "process_image",
        "description": (
            "Post-process a local image at $0 cost with ImageMagick: floodfill background removal, "
            "auto-trim, resize, square padding, and format conversion."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string"},
                "output_path": {"type": "string"},
                "remove_bg": {"type": "boolean", "default": False},
                "fuzz_percent": {"type": "number", "default": 10.0},
                "trim": {"type": "boolean", "default": False},
                "resize": {"type": "string", "description": "ImageMagick geometry such as 512x512."},
                "pad_square": {"type": "boolean", "default": False},
            },
            "required": ["input_path", "output_path"],
        },
    },
    {
        "name": "list_media_capabilities",
        "description": "Inspect available media tools, local binaries, presets, and optional Gateway credit balance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "check_credits": {"type": "boolean", "default": False},
            },
        },
    },
]


def dispatch_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise MediaToolError("Tool arguments must be a JSON object")
    if name == "generate_voice":
        return generate_voice(
            text=str(arguments.get("text", "")),
            output_path=str(arguments.get("output_path", "")),
            preset=str(arguments.get("preset", "free")),
            model=arguments.get("model"),
            voice=arguments.get("voice"),
            instructions=arguments.get("instructions"),
            speed=arguments.get("speed"),
            output_format=arguments.get("output_format"),
            allow_paid=bool(arguments.get("allow_paid", False)),
        )
    if name == "generate_sfx":
        return generate_sfx(
            prompt=str(arguments.get("prompt", "")),
            output_path=str(arguments.get("output_path", "")),
            duration_sec=float(arguments.get("duration_sec", 2.0)),
            prompt_influence=arguments.get("prompt_influence"),
            loop=bool(arguments.get("loop", False)),
            model=str(arguments.get("model", SFX_DEFAULT_MODEL)),
            allow_paid=bool(arguments.get("allow_paid", False)),
        )
    if name == "generate_music":
        return generate_music(
            prompt=str(arguments.get("prompt", "")),
            output_path=str(arguments.get("output_path", "")),
            duration_sec=float(arguments.get("duration_sec", 15.0)),
            instrumental=bool(arguments.get("instrumental", True)),
            model=str(arguments.get("model", MUSIC_DEFAULT_MODEL)),
            allow_paid=bool(arguments.get("allow_paid", False)),
        )
    if name == "generate_image":
        refs = arguments.get("reference_images")
        return generate_image(
            prompt=str(arguments.get("prompt", "")),
            output_path=str(arguments.get("output_path", "")),
            preset=str(arguments.get("preset", "auto")),
            model=arguments.get("model"),
            size=arguments.get("size", "1024x1024"),
            aspect_ratio=arguments.get("aspect_ratio"),
            reference_images=[str(r) for r in refs] if isinstance(refs, list) else None,
            allow_paid=bool(arguments.get("allow_paid", False)),
        )
    if name == "transcribe_audio":
        return transcribe_audio(
            input_path=str(arguments.get("input_path", "")),
            model=str(arguments.get("model", TRANSCRIBE_DEFAULT_MODEL)),
            language=arguments.get("language"),
            allow_paid=bool(arguments.get("allow_paid", False)),
        )
    if name == "mix_audio":
        return mix_audio(
            tracks=list(arguments.get("tracks") or []),
            output_path=str(arguments.get("output_path", "")),
            duration_sec=arguments.get("duration_sec"),
            normalize=bool(arguments.get("normalize", True)),
        )
    if name == "process_image":
        return process_image(
            input_path=str(arguments.get("input_path", "")),
            output_path=str(arguments.get("output_path", "")),
            remove_bg=bool(arguments.get("remove_bg", False)),
            fuzz_percent=float(arguments.get("fuzz_percent", 10.0)),
            trim=bool(arguments.get("trim", False)),
            resize=arguments.get("resize"),
            pad_square=bool(arguments.get("pad_square", False)),
        )
    if name == "list_media_capabilities":
        return list_media_capabilities(check_credits=bool(arguments.get("check_credits", False)))
    raise MediaToolError(f"Unknown tool: {name}")


def handle_mcp_request(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if req_id is None:
        return None

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or "2024-11-05")
        proto = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else "2025-03-26"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        try:
            result = dispatch_tool(tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except (MediaToolError, ValueError, TypeError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_mcp_stdio(stdin=None, stdout=None) -> int:
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()
            continue
        if not isinstance(msg, dict):
            continue
        reply = handle_mcp_request(msg)
        if reply is not None:
            out_stream.write(json.dumps(reply, ensure_ascii=False) + "\n")
            out_stream.flush()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="t3-media",
        description="Cross-provider media generation and local processing CLI + stdio MCP server",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("mcp", help="Run as a stdio MCP server")

    cap = sub.add_parser("capabilities", help="Show available tools, presets, and binaries")
    cap.add_argument("--credits", action="store_true", help="Query live Gateway credit balance")

    voice = sub.add_parser("voice", help="Generate speech/voiceover audio")
    voice.add_argument("text", help="Text to speak (or '-' to read from stdin)")
    voice.add_argument("-o", "--output", required=True, help="Output audio path (.mp3 or .wav)")
    voice.add_argument("--preset", choices=list(VOICE_PRESETS), default="free")
    voice.add_argument("--model", help="Explicit gateway speech model ID")
    voice.add_argument("--voice", help="Voice name or ElevenLabs voice ID")
    voice.add_argument("--instructions", help="Speaking style instructions")
    voice.add_argument("--speed", type=float, help="Speed multiplier (0.25 to 4.0)")
    voice.add_argument("--format", choices=("mp3", "wav"), dest="output_format")
    voice.add_argument("--allow-paid", action="store_true", help="Allow paid Gateway fallback")

    sfx = sub.add_parser("sfx", help="Generate a sound effect")
    sfx.add_argument("prompt", help="Sound effect description")
    sfx.add_argument("-o", "--output", required=True, help="Output audio path")
    sfx.add_argument("--duration", type=float, default=2.0, help="Duration in seconds (0.5 to 22.0)")
    sfx.add_argument("--influence", type=float, help="Prompt influence (0.0 to 1.0)")
    sfx.add_argument("--loop", action="store_true", help="Loopable sound effect")
    sfx.add_argument("--allow-paid", action="store_true", help="Allow paid Gateway fallback")

    music = sub.add_parser("music", help="Generate music or BGM")
    music.add_argument("prompt", help="Music style and mood description")
    music.add_argument("-o", "--output", required=True, help="Output audio path")
    music.add_argument("--duration", type=float, default=15.0, help="Duration in seconds (3.0 to 120.0)")
    music.add_argument("--vocals", action="store_true", help="Allow vocals instead of forcing instrumental")
    music.add_argument("--allow-paid", action="store_true", help="Allow paid Gateway fallback")

    img = sub.add_parser("image", help="Generate an image (subscription Nano Banana / Codex by default)")
    img.add_argument("prompt", help="Image prompt")
    img.add_argument("-o", "--output", required=True, help="Output image path")
    img.add_argument("--preset", choices=list(IMAGE_PRESETS), default="auto")
    img.add_argument("--model", help="Explicit model ID")
    img.add_argument("--size", default="1024x1024", help="WxH size")
    img.add_argument("--aspect-ratio", help="Aspect ratio such as 16:9")
    img.add_argument("--ref", action="append", dest="reference_images", help="Reference image path (repeatable)")
    img.add_argument("--allow-paid", action="store_true", help="Allow paid Gateway fallback")

    tr = sub.add_parser("transcribe", help="Transcribe a local audio file")
    tr.add_argument("input", help="Input audio file")
    tr.add_argument("--model", default=TRANSCRIBE_DEFAULT_MODEL)
    tr.add_argument("--language", help="Optional ISO language code")
    tr.add_argument("--allow-paid", action="store_true", help="Allow paid Gateway fallback")

    mix = sub.add_parser("mix", help="Mix multiple local audio tracks with ffmpeg")
    mix.add_argument("-o", "--output", required=True, help="Output mixed audio path")
    mix.add_argument(
        "--track",
        action="append",
        required=True,
        help="Track JSON object or file path (repeatable)",
    )
    mix.add_argument("--duration", type=float, help="Optional output duration in seconds")
    mix.add_argument("--no-normalize", action="store_true", help="Disable loudness normalization")

    pimg = sub.add_parser("process-image", help="Post-process a local image with ImageMagick")
    pimg.add_argument("input", help="Input image path")
    pimg.add_argument("-o", "--output", required=True, help="Output image path")
    pimg.add_argument("--remove-bg", action="store_true")
    pimg.add_argument("--fuzz", type=float, default=10.0)
    pimg.add_argument("--trim", action="store_true")
    pimg.add_argument("--resize", help="ImageMagick geometry such as 512x512")
    pimg.add_argument("--pad-square", action="store_true")

    return parser


def _parse_track_arg(raw: str) -> dict[str, Any]:
    raw_stripped = raw.strip()
    if raw_stripped.startswith("{"):
        parsed = json.loads(raw_stripped)
        if not isinstance(parsed, dict):
            raise MediaToolError("--track JSON must be an object")
        return parsed
    return {"path": raw}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "mcp":
        return serve_mcp_stdio()

    try:
        if args.command == "capabilities":
            result = list_media_capabilities(check_credits=args.credits)
        elif args.command == "voice":
            text = sys.stdin.read() if args.text == "-" else args.text
            result = generate_voice(
                text=text,
                output_path=args.output,
                preset=args.preset,
                model=args.model,
                voice=args.voice,
                instructions=args.instructions,
                speed=args.speed,
                output_format=args.output_format,
                allow_paid=args.allow_paid,
            )
        elif args.command == "sfx":
            result = generate_sfx(
                prompt=args.prompt,
                output_path=args.output,
                duration_sec=args.duration,
                prompt_influence=args.influence,
                loop=args.loop,
                allow_paid=args.allow_paid,
            )
        elif args.command == "music":
            result = generate_music(
                prompt=args.prompt,
                output_path=args.output,
                duration_sec=args.duration,
                instrumental=not args.vocals,
                allow_paid=args.allow_paid,
            )
        elif args.command == "image":
            result = generate_image(
                prompt=args.prompt,
                output_path=args.output,
                preset=args.preset,
                model=args.model,
                size=args.size,
                aspect_ratio=args.aspect_ratio,
                reference_images=args.reference_images,
                allow_paid=args.allow_paid,
            )
        elif args.command == "transcribe":
            result = transcribe_audio(
                input_path=args.input,
                model=args.model,
                language=args.language,
                allow_paid=args.allow_paid,
            )
        elif args.command == "mix":
            tracks = [_parse_track_arg(item) for item in args.track]
            result = mix_audio(
                tracks=tracks,
                output_path=args.output,
                duration_sec=args.duration,
                normalize=not args.no_normalize,
            )
        elif args.command == "process-image":
            result = process_image(
                input_path=args.input,
                output_path=args.output,
                remove_bg=args.remove_bg,
                fuzz_percent=args.fuzz,
                trim=args.trim,
                resize=args.resize,
                pad_square=args.pad_square,
            )
        else:
            raise MediaToolError(f"Unsupported command: {args.command}")
    except (MediaToolError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
