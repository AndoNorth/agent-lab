# The live pass

## Sub-features

- A clean start: `reset-sandbox.sh` leaves every ticket `agent:ready` with no agent comment and no `agent/*` branch.
- The live stack: n8n, Temporal and the worker on the live profile, with a private Ollama unless `--host-ollama`.
- Per ticket: the run starts through the product's own API, clarifying questions are answered only with `--answer`, both gates are approved, and each step is compared with GitHub.
- The independent view: `verify-sandbox.sh` reads the ticket's state, labels, agent comments and pull requests straight from the GitHub API before and after.
- A clean end: a run of the pass that a failed check left unfinished is cancelled, so the next pass on its ticket can start, then a reset again, unless `--keep` is passed to the script, which leaves both as they ended.
- The cancel path with `--cancel`.
- The stand-in route with `--stand-in` (no GPU, no Ollama): the stand-in dispatch host runs the real claude on Claude models, a person pastes their own token on the Start page and starts the run (or `--claude-token-file` starts it with a token read from a private file), and the pass runs `check-live.sh --run`, `check-token-leak.sh --run --finish` (which also searches the real pull requests and ticket comments) and `check-live.sh --run` again.

## How to get to it (user POV)

The owner runs `./scripts/live-pass.sh --ticket BUG-403`, or uses the web app against the live stack and answers the gates by hand.

## Driving it with the harness

```bash
export SFCT_VERIFY_PROFILE=live
$S/run.sh sandbox script -- --ticket BUG-403 [--ticket BUG-404 --answer] [--cancel]
```

```bash
$S/run.sh sandbox script -- --stand-in --ticket BUG-403 [--run RUN_ID | --claude-token-file FILE]   # the Start page of the copy is printed and the token pasted there, or FILE starts the run
.claude/skills/verify-sfct-sandbox/doctor.sh --stand-in                  # the doctor for this route
```

`prepare.sh` runs the doctor and records ownership.
`verify.sh` then calls `scripts/live-pass.sh` with the same flags and `--down`, so the live stacks stop at the end unless `--keep-stack` is passed.
Afterwards compare with `gh-axi issue view <n>` and `gh-axi pr view <n>`.

## Gotchas

- It takes several minutes per ticket: run it in the background.
- BUG-404 is the vague ticket and asks questions.
  Without `--answer` the pass waits for a person on the run page.
- A pass that is interrupted leaves the sandbox dirty and the live stack up: run `doctor.sh` (it names the leftovers), then `$S/cleanup.sh`, which stops the live stack this skill recorded.
- Not run on a machine with no GPU or no sandbox token: report that, name the reason, and do not claim the mock rehearsal as a substitute.
