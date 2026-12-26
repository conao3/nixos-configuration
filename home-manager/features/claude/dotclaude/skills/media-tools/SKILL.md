---
name: media-tools
description: Cross-provider creative and specialist tool orchestration in T3 Code (images via Nano Banana or Codex, voice/TTS, sound effects, music via ElevenLabs free tier or browser Google Flow/Lyria, transcription, audio mixing, image post-processing, multimodal inspection, deep research, and Office docs).
---

# Media and Specialist Tools in T3 Code

Every agent in T3 Code can combine tools across providers without being limited to its own native modalities.

## Capability Map

| Need | Primary Path | Cost Model |
|---|---|---|
| Image generation / sprites / cover art | `delegate_task` (omit `target`; auto-routes to `image-gen`: Antigravity Nano Banana, Codex `image_gen` fallback) | Existing subscriptions |
| Direct batch / Flux / Recraft image API | `media-tools` MCP `generate_image` (`t3-media image`) | Vercel AI Gateway |
| Voiceover / narration (JP / EN) | `media-tools` MCP `generate_voice` (`t3-media voice`) | Fish Audio `s3-pro-free` ($0 direct) or ElevenLabs 10k/mo free tier, Gateway fallback |
| Sound effects (SFX, 0.5 to 22s) | `media-tools` MCP `generate_sfx` (`t3-media sfx`) | ElevenLabs direct (10k/mo free tier, hard-capped), Gateway fallback |
| Music / BGM (3 to 120s) | `media-tools` MCP `generate_music` (`t3-media music`) | ElevenLabs direct (10k/mo free tier, hard-capped), Gateway fallback |
| Long/custom music (Lyria) or video (Veo) | Browser (`chrome-devtools` or `delegate_task`) with Google Flow (Google AI Ultra, 25,000 credits/month) | Existing subscription |
| Audio transcription (STT) | `media-tools` MCP `transcribe_audio` (`t3-media transcribe`) | ElevenLabs direct (10k/mo free tier), Gateway fallback |
| Layering voice + SFX + BGM | `media-tools` MCP `mix_audio` (`t3-media mix`) | `$0` local `ffmpeg` |
| Transparent PNG / trim / resize | `media-tools` MCP `process_image` (`t3-media process-image`) | `$0` local ImageMagick |
| Inspect local audio, video, PDF, XLSX | `delegate_task` (omit `target`; auto-routes to `media-inspect`: Antigravity native multimodal `read_file`) | Existing subscription |
| Multi-source deep research | `delegate_task` (omit `target`; auto-routes to `deep-research`: Codex plugin or Gemini Task) | Existing subscription |
| Slide decks, spreadsheets, PDFs, charts | `delegate_task` (omit `target`; auto-routes to `doc-office`: Codex plugins) | Existing subscription |

## Voice Presets (`generate_voice` / `t3-media voice`)

- `free` (default): Fish Audio `s3-pro-free` direct (`$0` fair-use), auto-fallback to Gateway `mai-voice-2.1-flash`
- `expressive`: ElevenLabs `eleven-v3` direct (10k/mo free quota, supports `[laughs]`, `[whispers]`, `[sighs]`), Gateway fallback
- `fast`: `microsoft/mai-voice-2.1-flash` via Gateway (~1s, JP/EN)
- `natural`: `google/gemini-3.8-flash-lite-tts` via Gateway (auto-converts WAV to MP3 when `.mp3` is requested)
- `fish`: Fish Audio `s3-pro-free` direct, Gateway `fish-audio/s2.1-pro` fallback
- `local`: local `speak` (Piper, `$0` offline English)

## Multi-Asset Production Pattern

When producing a rich demo, trailer, game asset pack, or audio-visual piece:

1. Fan out independent assets in parallel:
   - Delegate artwork/sprites via `delegate_task` (clear art direction, background color, aspect ratio, output path).
   - Call `generate_voice`, `generate_sfx`, and `generate_music` via `media-tools` (or `t3-media`).
2. Post-process images locally with `process_image` (`remove_bg`, `trim`, `resize`, `pad_square`).
3. Layer voiceover, SFX hits, and ducked BGM with `mix_audio` (`volume`, `delay_ms`, `fade_in_sec`, `fade_out_sec`, `normalize: true`).
4. Inspect final audio/video outputs by delegating a check (`media-inspect`) or reading rendered frames.

## Budget Guardrails

- Prefer subscription-backed `delegate_task` (`image-gen`) for general illustrations; reserve `generate_image` for programmatic batch jobs or Flux/Recraft styles.
- Keep `generate_music` clips concise (15 to 45s) unless a longer track is explicitly needed; check live ElevenLabs free quota and Gateway balance with `list_media_capabilities(check_credits=true)` or `t3-media capabilities --credits`.
