# Pass bar (written before the first model run)

Written at 2026-10-15T20:34:41Z (epoch 1792096481), before any attempt was run.

Applies per candidate model, on the one seeded issue, 5 attempts each, run through the pass-through proxy:

- **Proof 1 (tool calls)**: at least 3 consecutive valid tool calls (read, edit, run tests) in one attempt's transcript.
- **Proof 2 (continue bar, the spec's proposal, unchanged)**: a non-empty diff in at least 3 of 5 attempts, and a diff that passes the verification command in at least 1 of 5.
- **Go for the local implement path**: at least one candidate clears the proof 2 bar AND stays 100% on the GPU AND no attempt hangs without the idle timeout ending it.
  If none clears it, the recommendation is Haiku by default for implement (O3 option c), local for plan and the pipeline demo.
- **Attempt limits**: 600 s wall clock per attempt (the spec's runner default is 900 s; this is shorter to keep the spike inside its time box).
  A timeout counts as a failed attempt, and its partial diff is still recorded.
- **Time box**: one working day of wall time for the whole spike.
  Candidates are dropped early (3 attempts, 0 non-empty diffs) to protect the box, and that is recorded.
- **Counts the spec cares about**: wall time, turns, input and output tokens as Claude Code reports them and as Ollama reports them (through the proxy), and the context length in use.
- **Not run**: proof 8 (Haiku baseline, no Anthropic API key) and proof 5 against the real sandbox repo (no token). Proof 5 uses a local bare repo and a hand-made PR payload.

## Amendments made during the run

Recorded in the order they happened.
The bar itself (3 of 5 non-empty, 1 of 5 passing) did not change.

- The matrix was stopped after `devstral:24b` attempt 4 and `qwen3:14b` was not run, on the captain's instruction to stop widening it and keep two or three finalists.
  `devstral:24b` also had a third of the model on the CPU and took about 190 s per attempt.
- The Qwen coder 32k and 64k tags and the Qwen2.5-Coder GGUF were not run: same weights and chat template as the 16k tag, which failed with 0 of 3.
- The other harnesses (opencode, pi, codex) got a bounded try: 3 attempts of 300 s each with `gemma4:latest`, in default configuration.
- The first matrix attempts ran with Claude Code's default `auto` permission mode, which adds a model-judged classifier call per tool call.
  They were discarded and everything was rerun with `--permission-mode dontAsk`.
