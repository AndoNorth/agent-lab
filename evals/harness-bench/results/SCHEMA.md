# Results schema (version 1)

One JSON object per line, one line per attempt, in `results/*.jsonl`.
Bulky raw logs, local paths and model prose are not stored.
A new schema version adds fields or changes meaning, bumps `schema_version`, and gets a new file, so old files stay readable.

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | Always 1 in this file format |
| `issue` | string | Seeded issue id, the directory name under `issues/` |
| `harness` | string | `claude_code`, `opencode`, `pi` or `codex` |
| `harness_version` | string or null | Output of the harness's `--version` when the results were exported |
| `harness_mode` | string or null | Claude Code only: `bare` (3 tools, tiny prompt) or `full` (six tools, normal prompt) |
| `model` | string | Ollama tag the harness was pointed at |
| `label` | string | Run label, `<candidate>-<harness or mode>` |
| `attempt` | int | 1-based attempt number within the label |
| `ollama_context_length` | int or null | Context length Ollama reported for the loaded model (`/api/ps`) |
| `ollama_gpu_percent` | int or null | Share of the loaded model in VRAM |
| `non_empty_diff` | bool | The agent changed at least one file (bytecode and caches ignored) |
| `verify_pass` | bool | The issue's verification command passed on the pristine tests with a non-empty diff |
| `timed_out` | bool | Killed by the attempt wall clock |
| `exit_code` | int | The harness process exit code (124 is a timeout) |
| `wall_s` | number | Wall clock seconds for the harness process |
| `turns` | int or null | Harness-reported turns or steps |
| `tool_calls`, `tool_errors` | int | Tool calls the harness made and how many failed or were invalid |
| `max_consecutive_valid_tool_calls` | int | Longest run of successful tool calls (proof 1 needs 3) |
| `api_retries` | int or null | Model-call retries the harness reported (broken streams, tool-call parse failures) |
| `model_calls` | int | Model requests seen by the proxy (0 when the harness bypassed the proxy) |
| `input_tokens`, `output_tokens` | int | Summed over all model calls |
| `max_call_input_tokens` | int | Largest prompt of any single call, which sets the context length needed |
| `usage_source` | string | `ollama_via_proxy` (Ollama's own counts) or `harness_report` |
| `files_changed` | string[] | Paths changed, relative to the repo |
