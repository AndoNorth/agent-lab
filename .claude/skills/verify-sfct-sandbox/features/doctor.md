# The doctor

## Sub-features

- Env files: the owner's `stacks/n8n/.env` and `stacks/ticket-agent/.env` exist, and the names the live profile needs are set (names only).
- Stale names: `reject_old_env_names` finds a variable this repo has since renamed.
- No OAuth token: a Claude subscription token in the environment fails the doctor.
- The model: `anthropic` needs `ANTHROPIC_API_KEY`, and `ollama` needs the binary, the model pulled and a GPU.
- Isolation: the live copy's compose projects and ports are free, or recorded as this skill's.
- The sandbox: readable and pushable through `lib/sandbox.sh`, and clean according to `reset-sandbox.sh --dry-run`.

## How to get to it (user POV)

The owner reads `docs/guides/dev-env-setup.md` and runs the pieces by hand.
Here:

```bash
.claude/skills/verify-sfct-sandbox/doctor.sh              # live
.claude/skills/verify-sfct-sandbox/doctor.sh --rehearse   # the shared doctor against the mock copy
```

## Driving it with the harness

Read the last line: `doctor: worth driving`, or a verdict that names the failing lines.
A sandbox that is not clean prints the output of the dry run, so you can see what a pass would delete, and `--allow-reset` accepts it.

## Gotchas

- It reads only: the dry run changes nothing, and no value is printed.
- On a machine without the owner's env files every live check fails with the file it expected.
  That is the correct result, not a bug.
