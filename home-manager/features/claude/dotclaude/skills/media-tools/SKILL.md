---
name: media-tools
description: Subscription-first cross-provider creative and specialist tool orchestration via ContextForge MCP (`media-tools`) and T3 Code delegation (Nano Banana and Codex image_gen via existing subscriptions, Fish Audio and ElevenLabs free-tier audio, browser Google Flow/Lyria, local ffmpeg/ImageMagick, multimodal inspection, deep research, and Office docs).
---

# Media and Specialist Tools

Every tool defaults to **existing subscriptions and $0 free quotas**. Paid Vercel AI Gateway fallback is disabled by default (`allow_paid: false`) and only runs when explicitly requested.

The `media-tools` MCP service is exposed through ContextForge (`contextforge` / `contextforge-full`) for all agents via `search_tools` / `describe_tool` / `call_tool`, and is also available locally via the `t3-media` CLI.

## Capability Map

| Need | Primary Path | Cost Model |
|---|---|---|
| Image generation / sprites / cover art | `delegate_task` (`image-gen`) or `media-tools` `generate_image` (`preset: "auto"`: Antigravity Nano Banana -> Codex `image_gen`) | Existing subscriptions ($0 extra) |
| Voiceover / narration (JP / EN) | `media-tools` `generate_voice` (`preset: "free"`: Fish Audio `s3-pro-free` -> ElevenLabs 10k/mo free tier) | $0 free tiers |
| Sound effects (SFX, 0.5 to 22s) | `media-tools` `generate_sfx` (`t3-media sfx`) | ElevenLabs 10k/mo free tier ($0, hard-capped) |
| Music / BGM (3 to 120s) | `media-tools` `generate_music` (`t3-media music`) | ElevenLabs 10k/mo free tier ($0, hard-capped) |
| Long/custom music (Lyria) or video (Veo) | Browser (`chrome-devtools` or `delegate_task`) with Google Flow (Google AI Ultra, 25,000 credits/month) | Existing subscription ($0 extra) |
| Audio transcription (STT) | `media-tools` `transcribe_audio` (`t3-media transcribe`) | ElevenLabs 10k/mo free tier ($0) |
| Layering voice + SFX + BGM | `media-tools` `mix_audio` (`t3-media mix`) | $0 local `ffmpeg` |
| Transparent PNG / trim / resize | `media-tools` `process_image` (`t3-media process-image`) | $0 local ImageMagick |
| Inspect local audio, video, PDF, XLSX | `delegate_task` (omit `target`; auto-routes to `media-inspect`: Antigravity native multimodal `read_file`) | Existing subscription |
| Multi-source deep research | `delegate_task` (omit `target`; auto-routes to `deep-research`: Codex plugin or Gemini Task) | Existing subscription |
| Slide decks, spreadsheets, PDFs, charts | `delegate_task` (omit `target`; auto-routes to `doc-office`: Codex plugins) | Existing subscription |

## Image Presets (`generate_image` / `t3-media image`)

- `auto` (default): Antigravity Nano Banana (`agy.agent001`, Google AI Ultra) -> Codex `image_gen` (`codex.agent001`, ChatGPT sub)
- `nanobanana`: Antigravity Nano Banana only ($0 sub)
- `codex`: Codex `image_gen` only ($0 sub, supports native transparent background)
- Explicit paid opt-ins: `gateway-fast`, `gateway-quality`, `gateway-vector`, `gateway-gpt` (or `allow_paid: true`)

## Voice Presets (`generate_voice` / `t3-media voice`)

- `free` (default): Fish Audio `s3-pro-free` direct ($0) -> ElevenLabs `eleven_v3` free tier ($0)
- `expressive`: ElevenLabs `eleven_v3` direct (10k/mo free quota, supports `[laughs]`, `[whispers]`, `[sighs]`)
- `fish`: Fish Audio `s3-pro-free` direct ($0)
- `local`: local `speak` (Piper, $0 offline English)
- Explicit paid opt-ins: `fast` (`mai-voice-2.1-flash`), `natural` (`gemini-3.8-flash-lite-tts`), or `allow_paid: true`

## Multi-Asset Production Pattern

1. Fan out independent assets in parallel:
   - Images via `delegate_task` (`image-gen`) or `generate_image` (`preset: "auto"`, pass `reference_images` when matching an existing art style).
   - Voice, SFX, and music via `generate_voice`, `generate_sfx`, and `generate_music`.
2. Post-process images locally with `process_image` (`remove_bg`, `trim`, `resize`, `pad_square`).
3. Layer voiceover, SFX hits, and ducked BGM with `mix_audio` (`volume`, `delay_ms`, `fade_in_sec`, `fade_out_sec`, `normalize: true`).
4. Inspect final audio/video outputs via `delegate_task` (`media-inspect`).
