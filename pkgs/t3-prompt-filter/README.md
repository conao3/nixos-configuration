# t3-prompt-filter

Call-center prompt filter plugin for T3 Code and standalone CLI.

Rewrites raw human messages into calm, constructive, high-expectation prompts for coding agents using Antigravity (`gemini-4-hydrogen-low` / `gemini-4-neon-low`).

## T3 Code Plugin Protocol

T3 Code discovers a prompt filter plugin in this order:

1. `T3_PROMPT_FILTER_COMMAND` environment variable (empty string disables).
2. Executable file at `~/.t3/userdata/plugins/prompt-filter`.
3. `DEFAULT_PROMPT_FILTER_COMMAND` embedded by `pkgs/t3code.nix`.

A plugin executable implements two subcommands:

- `<plugin> manifest` -> prints JSON:
  ```json
  {
    "name": "Call Center Filter",
    "options": [
      { "id": "hydrogen", "label": "Hydrogen", "description": "Fast call-center filter (Gemini 4 Hydrogen)" },
      { "id": "neon", "label": "Neon", "description": "High-quality call-center filter (Gemini 4 Neon)" }
    ]
  }
  ```
- `<plugin> apply` -> reads JSON on stdin (`{ "optionId", "text", "context" }`) and prints JSON on stdout (`{ "text", "changed" }`).

## Configuration

Optional TOML configuration at `~/.config/t3-prompt-filter/config.toml` (override path with `T3_PROMPT_FILTER_CONFIG`):

```toml
name = "Call Center Filter"
timeout_sec = 45
# system_prompt = "..."
# system_prompt_file = "~/.config/t3-prompt-filter/prompt.md"
# history_path = "~/.local/state/t3-prompt-filter/history.jsonl" # empty string disables logging

[[option]]
id = "hydrogen"
label = "Hydrogen"
model = "gemini-4-hydrogen-low"
description = "Fast call-center filter (Gemini 4 Hydrogen)"

[[option]]
id = "neon"
label = "Neon"
model = "gemini-4-neon-low"
description = "High-quality call-center filter (Gemini 4 Neon)"
```

## Standalone CLI

```sh
t3-prompt-filter --model hydrogen "また手抜きしてるじゃん、テスト通るように直して"
echo "また手抜きしてるじゃん、直して" | t3-prompt-filter --model neon
```
