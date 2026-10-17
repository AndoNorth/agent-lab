# Harness benchmark

Measures whether a local model, driven by a tool-using coding harness through Ollama, can fix a small seeded issue.
It started as the slice 3 feasibility spike of the ticket-to-MR agent PoC (`docs/superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md`, section "Observed results (spike)") and is kept as a benchmark so the same issues and the same pass bar can be rerun against a different harness or model.

It lives in `evals/` and not in `scripts/spikes/` because it is meant to be rerun for as long as the harness and model choices exist, and `scripts/` holds one-off tooling.
`scripts/spikes/README.md` points here.

## What is in here

| Path | Purpose |
|---|---|
| `issues/<id>/` | One seeded issue as data: `issue.json` (plan hint, verification command, files restored before verifying, plan checks), `ISSUE.md` (the ticket), `repo/` (the files the agent starts from) |
| `PASS-BAR.md` | The pass bar, written before the first run |
| `run-attempt.sh` | One attempt for one harness and model: clone, run the harness, verify, summarise |
| `run-matrix.sh` | N attempts per candidate, with the early drop rule |
| `proxy.py` | Pass-through proxy that records the usage Ollama reports, strips a `/run/<id>` prefix, and can inject faults |
| `summarize.py`, `report.py`, `export-results.py` | Per-attempt summary, the comparison table, and the committed results file |
| `to_job_result.py`, `proof5-commit-push-pr.sh` | Maps an attempt onto the runner's job result, and the publish step (proofs 4 and 5) |
| `fault-test.sh`, `cancel-test.sh`, `plan-from-digest.py` | Proofs 7, 6 and 9 |
| `results/` | Committed numbers (`*.jsonl`) and `SCHEMA.md` |

## Requirements

`ollama` serving the model, `git`, `python3` with `pytest`, and the harness CLI (`claude`, `opencode`, `pi` or `codex`).
Nothing is installed or configured for you.
Every harness is given throwaway config under `$AIATM_SPIKE_DATA`, never your real config or credentials.

## Rerun

```bash
export AIATM_SPIKE_DATA=$HOME/.cache/harness-bench   # scratch output, the default
cd evals/harness-bench
./seed-repo.sh                                  # builds the throwaway bare repo from issues/truncate-suffix
AIATM_OLLAMA_URL=http://127.0.0.1:11434 ./start-proxy.sh
```

One harness and model pair, 5 attempts:

```bash
# Claude Code (reference), normal prompt: label g4-full
./run-matrix.sh full 5 gemma4:latest=g4
# another harness: label g4-opencode, g4-pi, g4-codex (the label is <candidate>-<AIATM_HARNESS_LABEL>)
AIATM_HARNESS=opencode AIATM_HARNESS_LABEL=opencode AIATM_ATTEMPT_TIMEOUT_S=300 ./run-matrix.sh full 5 gemma4:latest=g4
AIATM_HARNESS=pi       AIATM_HARNESS_LABEL=pi       ./run-matrix.sh full 5 gemma4:latest=g4
AIATM_HARNESS=codex    AIATM_HARNESS_LABEL=codex    ./run-matrix.sh full 5 gemma4:latest=g4
# another Ollama server for one candidate: gemma4:e2b=g4e2b@http://127.0.0.1:11435
```

The candidate is `<ollama tag>=<label>[@<ollama url>]`, and the label is the prefix used in the results.
Check the model has the `tools` capability first (`ollama show <tag>`).
A context length above Ollama's default of 4096 is needed: set `OLLAMA_CONTEXT_LENGTH=32768` on the server (`start-ollama-throwaway.sh` starts a throwaway one on :11435).

Read the numbers and save them:

```bash
python3 report.py g4                            # table for labels starting with g4
python3 export-results.py results/my-run.jsonl --issue truncate-suffix
```

Attempt directories under `$AIATM_SPIKE_DATA/attempts/` keep the raw event stream, the diff and the verify output for each attempt.
`resummarize.sh` rebuilds the summaries after a change to `summarize.py`.

## Add an issue

1. Create `issues/<id>/repo/` with the starting files (a failing test is the verification).
2. Add `issues/<id>/ISSUE.md`, the ticket text.
3. Add `issues/<id>/issue.json` with the same keys as `issues/truncate-suffix/issue.json`: `plan`, `verify_command`, `restore_before_verify` (the files the agent must not be able to edit, restored before verifying), and `plan_checks` (proof 9).
4. Run with `AIATM_ISSUE_ID=<id> ./seed-repo.sh` and then `AIATM_ISSUE_ID=<id> ./run-matrix.sh ...`.

## Add a harness

Add a `run_<name>` function to `run-attempt.sh` that runs the harness non-interactively in the current directory, prints its JSON events to stdout, and uses only throwaway config under `$OUT`.
Then add a branch for `<name>` in `summarize.py` that turns its events into the ordered tool calls (ok or failed), the final text and the reported usage.
It is scored by the same verification command and pass bar as the others.

## Pass bar and what the numbers mean

See `PASS-BAR.md`.
Counts are per candidate over its attempts: `non-empty diff`, `passes verify` (the verification command passes on the pristine tests), and the cost columns (wall time, turns, tokens as Ollama reports them through the proxy).
A harness that bypasses the proxy (codex, see the spec) reports its own usage, and the `usage_source` field says which.
