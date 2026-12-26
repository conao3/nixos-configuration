#!/usr/bin/env python3
"""Unit tests for pkgs/t3-media/t3-media.py."""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

TOOL_PATH = pathlib.Path(__file__).resolve().parents[1] / "t3-media" / "t3-media.py"
SPEC = importlib.util.spec_from_file_location("t3_media", TOOL_PATH)
assert SPEC is not None and SPEC.loader is not None
t3_media = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(t3_media)


class T3MediaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_mcp_initialize_list_and_call_capabilities(self) -> None:
        in_lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_media_capabilities", "arguments": {}}}),
        ]
        out = io.StringIO()
        code = t3_media.serve_mcp_stdio(io.StringIO("\n".join(in_lines) + "\n"), out)
        self.assertEqual(code, 0)
        replies = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "media-tools")
        tool_names = [t["name"] for t in replies[1]["result"]["tools"]]
        self.assertEqual(
            tool_names,
            [
                "generate_voice",
                "generate_sfx",
                "generate_music",
                "generate_image",
                "transcribe_audio",
                "mix_audio",
                "process_image",
                "list_media_capabilities",
            ],
        )
        self.assertFalse(replies[2]["result"]["isError"])
        cap = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertIn("elevenlabs_direct_ready", cap)
        self.assertIn("fish_audio_direct_ready", cap)
        self.assertIn("agy.agent001", cap["binaries"])
        self.assertIn("codex.agent001", cap["binaries"])

    def test_generate_voice_uses_free_tiers_and_blocks_paid_unless_opted_in(self) -> None:
        fake_mp3 = b"ID3\x04\x00\x00\x00\x00testmp3"
        out_free = self.root / "free.mp3"
        with (
            mock.patch.object(t3_media, "_load_fish_audio_key", return_value="sk-fish-test"),
            mock.patch.object(t3_media, "_direct_post_bytes", return_value=fake_mp3) as direct_mock,
            mock.patch.object(t3_media, "_probe_audio_duration", return_value=1.1),
        ):
            res = t3_media.generate_voice(text="Hello", output_path=str(out_free), preset="free")
        self.assertEqual(res["provider"], "fish-audio-direct")
        self.assertEqual(res["cost_usd"], 0.0)
        self.assertEqual(direct_mock.call_args.kwargs["headers"]["model"], "s3-pro-free")

        # Expressive refuses paid Gateway when allow_paid is False
        out_expr = self.root / "voice.mp3"
        with (
            mock.patch.object(t3_media, "_load_elevenlabs_key", return_value="sk_el_test"),
            mock.patch.object(t3_media, "_direct_post_bytes", side_effect=t3_media._FallbackEligibleError("quota")),
        ):
            with self.assertRaises(t3_media.MediaToolError):
                t3_media.generate_voice(text="Hello", output_path=str(out_expr), preset="expressive")

        # Expressive falls back to Gateway when allow_paid is True
        fake_resp = {
            "audio": base64.b64encode(fake_mp3).decode("ascii"),
            "providerMetadata": {"gateway": {"cost": "0.0012"}},
            "warnings": [],
        }
        with (
            mock.patch.object(t3_media, "_load_elevenlabs_key", return_value="sk_el_test"),
            mock.patch.object(t3_media, "_direct_post_bytes", side_effect=t3_media._FallbackEligibleError("quota")),
            mock.patch.object(t3_media, "_gateway_post", return_value=fake_resp) as post_mock,
            mock.patch.object(t3_media, "_probe_audio_duration", return_value=1.25),
        ):
            res2 = t3_media.generate_voice(text="Hello", output_path=str(out_expr), preset="expressive", allow_paid=True)

        self.assertEqual(out_expr.read_bytes(), fake_mp3)
        self.assertEqual(res2["provider"], "vercel-ai-gateway")
        self.assertEqual(res2["cost_usd"], 0.0012)
        self.assertEqual(post_mock.call_args.kwargs["payload"]["voice"], t3_media.DEFAULT_ELEVENLABS_VOICE)

    def test_generate_sfx_and_music_block_paid_unless_allow_paid(self) -> None:
        with self.assertRaises(t3_media.MediaToolError):
            t3_media.generate_sfx(prompt="click", output_path=str(self.root / "a.mp3"), duration_sec=30.0)
        with self.assertRaises(t3_media.MediaToolError):
            t3_media.generate_music(prompt="ambient", output_path=str(self.root / "b.mp3"), duration_sec=180.0)

        fake_mp3 = b"ID3\x04\x00\x00\x00\x00music"
        out_sfx = self.root / "sfx.mp3"
        with (
            mock.patch.object(t3_media, "_load_elevenlabs_key", return_value="sk_el_test"),
            mock.patch.object(t3_media, "_direct_post_bytes", return_value=fake_mp3),
            mock.patch.object(t3_media, "_probe_audio_duration", return_value=1.0),
        ):
            sfx_res = t3_media.generate_sfx(prompt="click", output_path=str(out_sfx), duration_sec=1.0)
        self.assertEqual(sfx_res["provider"], "elevenlabs-direct")
        self.assertEqual(sfx_res["cost_usd"], 0.0)

        out_music = self.root / "bgm.mp3"
        with mock.patch.object(t3_media, "_load_elevenlabs_key", return_value=None):
            with self.assertRaises(t3_media.MediaToolError):
                t3_media.generate_music(prompt="warm lo-fi", output_path=str(out_music), duration_sec=12.0)

        fake_resp = {"audio": base64.b64encode(fake_mp3).decode("ascii"), "providerMetadata": {"gateway": {"cost": "0.0075"}}}
        with (
            mock.patch.object(t3_media, "_load_elevenlabs_key", return_value=None),
            mock.patch.object(t3_media, "_gateway_post", return_value=fake_resp) as post_mock,
            mock.patch.object(t3_media, "_probe_audio_duration", return_value=12.0),
        ):
            res = t3_media.generate_music(prompt="warm lo-fi", output_path=str(out_music), duration_sec=12.0, allow_paid=True)
        self.assertEqual(res["provider"], "vercel-ai-gateway")
        self.assertEqual(
            post_mock.call_args.kwargs["payload"]["providerOptions"]["elevenlabs"],
            {"musicLengthMs": 12000, "forceInstrumental": True},
        )

    def test_generate_image_prefers_nanobanana_then_codex_and_blocks_paid(self) -> None:
        fake_png = b"\x89PNG\r\n\x1a\nfake"
        img_path = self.root / "art.png"

        def fake_codex(*, dest_file: pathlib.Path, **_kwargs) -> pathlib.Path:
            dest_file.write_bytes(fake_png)
            return dest_file

        # auto tries Nano Banana first, then falls back to Codex sub ($0)
        with (
            mock.patch.object(t3_media, "_run_agy_image_gen", side_effect=t3_media._FallbackEligibleError("503")),
            mock.patch.object(t3_media, "_run_codex_image_gen", side_effect=fake_codex),
            mock.patch.object(t3_media, "_probe_image_size", return_value=(1024, 1024)),
        ):
            res = t3_media.generate_image(prompt="icon", output_path=str(img_path))
        self.assertEqual(img_path.read_bytes(), fake_png)
        self.assertEqual(res["provider"], "codex-sub")
        self.assertEqual(res["cost_usd"], 0.0)
        self.assertTrue(any("antigravity-sub" in w for w in res["warnings"]))

        # When both subscriptions fail, default refuses paid Gateway
        with (
            mock.patch.object(t3_media, "_run_agy_image_gen", side_effect=t3_media._FallbackEligibleError("503")),
            mock.patch.object(t3_media, "_run_codex_image_gen", side_effect=t3_media._FallbackEligibleError("limit")),
        ):
            with self.assertRaises(t3_media.MediaToolError):
                t3_media.generate_image(prompt="icon", output_path=str(img_path))

        # Explicit gateway-fast still works when requested
        with (
            mock.patch.object(
                t3_media,
                "_gateway_post",
                return_value={"images": [base64.b64encode(fake_png).decode("ascii")], "providerMetadata": {"gateway": {"cost": "0.014"}}},
            ),
            mock.patch.object(t3_media, "_probe_image_size", return_value=(512, 512)),
        ):
            res_gw = t3_media.generate_image(prompt="icon", output_path=str(img_path), preset="gateway-fast", size="512x512")
        self.assertEqual(res_gw["provider"], "vercel-ai-gateway")
        self.assertEqual(res_gw["cost_usd"], 0.014)

    def test_transcribe_direct_and_mcp_error(self) -> None:
        audio_path = self.root / "clip.mp3"
        audio_path.write_bytes(b"ID3test")
        with (
            mock.patch.object(t3_media, "_load_elevenlabs_key", return_value="sk_el_test"),
            mock.patch.object(
                t3_media,
                "_direct_post_bytes",
                return_value=json.dumps({"text": "hello direct", "language_code": "en", "words": []}).encode(),
            ),
        ):
            tr = t3_media.transcribe_audio(input_path=str(audio_path), language="en")
        self.assertEqual(tr["text"], "hello direct")
        self.assertEqual(tr["provider"], "elevenlabs-direct")
        self.assertEqual(tr["cost_usd"], 0.0)

        reply = t3_media.handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "generate_sfx", "arguments": {"prompt": "", "output_path": "/tmp/x.mp3"}},
            }
        )
        assert reply is not None
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("error", json.loads(reply["result"]["content"][0]["text"]))


if __name__ == "__main__":
    unittest.main()
