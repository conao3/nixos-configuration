# t3-prompt-filter

Bidirectional call-center prompt filter plugin for T3 Code and standalone CLI.

- **Input filter (human -> agent)**: rewrites raw human messages into calm, constructive, high-expectation prompts while preserving all technical details.
- **Output filter (agent -> human)** translates replies into Japanese by default. It uses English for any part explicitly requested in English, including the entire reply when requested. It trims defensive filler and verbosity while preserving conclusions, file links, code blocks, errors, and next actions.

In the T3 Code composer, Input and Output each have a model picker and model-specific controls. Each selection is saved per thread and uses the selected provider instance for text generation. Switch a filter on to choose a model. Switching it off clears the saved selection. While the same composer is open, switching it back on restores the previous model and options. The picker accepts providers that support text generation or prompt filtering.

Open **Filter** and select **Instructions** under Input or Output to edit the instructions for this thread. Select **Save** to apply changes. **Reset to default** followed by **Save**, or saving an empty field, restores the configured default for that direction. Switching a filter off preserves its instructions. **Rewrite draft now** uses the input instructions.

The Devin ACP Registry agent runs each filter in a separate in-process summarizer session without tools or MCP servers. It uses the selected model, thought level and speed. Session mode and approval options do not apply. A temporary data directory links to the instance's credentials and keeps generated summaries out of the regular Devin history. This capability applies only to prompt filters.

The standalone CLI and preset filters use Antigravity (`gemini-4-hydrogen` / `gemini-4-neon`) with selectable effort presets (`low`, `medium`, `high`). `low` is the lowest effort Antigravity supports for Hydrogen and Neon.

## T3 Code Plugin Protocol

T3 Code discovers a prompt filter plugin in this order:

1. `T3_PROMPT_FILTER_COMMAND` environment variable (empty string disables).
2. Executable file at `~/.t3/userdata/plugins/prompt-filter`.
3. `DEFAULT_PROMPT_FILTER_COMMAND` embedded by `pkgs/t3code.nix`.

A plugin executable implements these subcommands.

- `<plugin> manifest` -> prints JSON:
  ```json
  {
    "name": "Call Center Filter",
    "supportsModelSelection": true,
    "inputSystemPrompt": "...",
    "outputSystemPrompt": "...",
    "options": [...],
    "inputOptions": [
      { "id": "hydrogen", "label": "Hydrogen (Low)", "description": "..." },
      { "id": "hydrogen-medium", "label": "Hydrogen (Med)", "description": "..." },
      { "id": "neon", "label": "Neon (Low)", "description": "..." },
      { "id": "neon-medium", "label": "Neon (Med)", "description": "..." }
    ],
    "outputOptions": [
      { "id": "hydrogen", "label": "Hydrogen (Low)", "description": "..." },
      { "id": "hydrogen-medium", "label": "Hydrogen (Med)", "description": "..." },
      { "id": "neon", "label": "Neon (Low)", "description": "..." },
      { "id": "neon-medium", "label": "Neon (Med)", "description": "..." },
      { "id": "neon-high", "label": "Neon (High)", "description": "..." }
    ]
  }
  ```
- `<plugin> apply` -> reads JSON on stdin (`{ "direction": "input" | "output", "optionId", "text", "context" }`) and prints JSON on stdout (`{ "text", "changed" }`).

The optional manifest fields `inputSystemPrompt` and `outputSystemPrompt` supply the defaults for the editors. The optional `systemPrompt` in an `apply` or `prepare` request overrides the corresponding instructions for that request. Conversation context and output formatting are added separately.

For plugins advertising `supportsModelSelection`, T3 stores `t3-model:` followed by a JSON model selection (instance, model and options) as the option ID. For these selections, `prepare` takes the same request as `apply` and returns `{ prompt, timeoutMs }`. T3 requests structured output with a `transcription` string from the provider. Then `finish` receives the request plus `model`, `filtered` and `elapsedMs`, records history, and returns the same result as `apply`.

## Reply Check

`t3-prompt-filter --check-reply [text]` lints a reply (or stdin) for the forbidden symbols U+00B7, U+30FB and U+2014 in prose and for URLs wrapped in inline code. It exits with 1 when it finds any.

The T3 Code server (`pkgs/t3code-reply-lint.patch`) applies the same rules to the final reply of every completed root turn, for every provider and with the output filter on or off. It checks the text the agent wrote and never changes it. Keep `replyLint.ts` in that patch in step with `check_reply`; both test suites share the same cases.

Each reply with violations adds one JSON line (thread, turn, provider instance, model, counts and up to three redacted samples) to `~/.local/state/t3-prompt-filter/reply-violations.jsonl` and one warning to the server log.

- `T3_REPLY_LINT_DISABLED=1` turns the check off.
- `T3_REPLY_LINT_LOG_PATH` overrides the log path.

## Configuration

Optional TOML configuration at `~/.config/t3-prompt-filter/config.toml` (override path with `T3_PROMPT_FILTER_CONFIG`):

```toml
name = "Call Center Filter"
# history_path = "~/.local/state/t3-prompt-filter/history.jsonl" # empty string disables logging

[input]
timeout_sec = 45
# system_prompt = "..."
# system_prompt_file = "~/.config/t3-prompt-filter/input-prompt.md"

[[input.option]]
id = "hydrogen"
label = "Hydrogen (Low)"
model = "gemini-4-hydrogen-low"
description = "Fastest input filter (Gemini 4 Hydrogen, lowest effort)"

[output]
timeout_sec = 60
# system_prompt = "..."
# system_prompt_file = "~/.config/t3-prompt-filter/output-prompt.md"

[[output.option]]
id = "neon-medium"
label = "Neon (Med)"
model = "gemini-4-neon-medium"
description = "Thorough output filter (Gemini 4 Neon, medium effort)"
```

## Standalone CLI

```sh
t3-prompt-filter --model hydrogen "また手抜きしてるじゃん、テスト通るように直して"
t3-prompt-filter --direction output --model neon-medium "申し訳ありません。先ほどは..."
```

## Reply Check

`--check-reply`, as the first argument, checks a Markdown reply from the remaining arguments or stdin. It does not call a model or change the text.

```sh
t3-prompt-filter --check-reply < reply.md
```

It prints one `line:column: message` per problem and exits with 1, or prints nothing and exits with 0. It reports:

- U+00B7, U+30FB, and U+2014 outside fenced code blocks, inline code, and link targets.
- Inline code outside fenced code blocks whose whole content is an HTTP(S) URL. Commands that contain a URL and code used as link text are accepted.
