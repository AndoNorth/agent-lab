# Dispatch features

The map of what `verify-sfct-dispatch` proves.

| Feature | Sub-features | How to reach it | Gotchas |
| --- | --- | --- | --- |
| Pairing | `hc machine add --via ssh` with the key `launch.sh` made, on the first run | `run.sh dispatch script`, then `docker exec <runner> hc machine ls` | The pairing is in the runner's home and is lost with the container, so the next run pairs again |
| Preflight | `.claude/preflight.sh` of the template, run on the host in a fresh sandbox | the first steps of any run | It needs `git`, `jq`, `python3`, `flock` and `timeout` on the host, which the image has |
| Plan and implement dispatch | the prompt and the dummy token staged on the host, `claude -p` started with `hc run --bg`, the stream-json events replayed into the trace | a run with a secret handle | The fake `claude` answers a session with no `Edit` tool with a `Read` of `README.md` and a plan, any other with an edit of that file. Its init event names `claude-haiku-5-5`, `claude-sonnet-5-5` or `claude-opus-5-5` for an alias, as claude 2.1.337 does, and the harness records that id |
| Copy back | the sandbox's `work/project` returns as an archive, checked by size and checksum, and the runner commits and pushes it | the branch of the run holds the edit | The host's `.git` never travels |
| Cleanup | sandbox, worktree, run branch, staged files and the hc session removed after a run, and no Claude Code state left in the lab user's home or `/tmp` | the "after the run" checks of `verify.sh` | A failed run is cleaned too, but this domain only runs the passing path. The fake `claude` writes `.claude.json`, `.claude/` and `claude-<uid>` where the real one does, so only the session's `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_TMPDIR` keep them in the sandbox |
| The token | a dummy value through `/webhook/secrets`, redeemed by the runner, never on the host afterwards | `scripts/check-token-leak.sh` and the host file search | The fake `claude` checks that a token is set and never prints it |
| A real session | the runner image's `claude` on the stand-in, a pasted token behind a secret handle, a real plan and edit, and the token nowhere at the merge request gate or after the run | `run.sh dispatch script -- --real-claude`, or `--real-claude --run <id>` for a run started on the Start page | It spends the token's own account. A run that has completed can no longer be leak-checked, because its handle is revoked |
| The run page | Preflight, Plan and Implement rows and the plan and merge request gates, started from the Start page | `run.sh dispatch playwright` | The model list of the page is `haiku`, `sonnet`, `opus`, and the step rows name the id the session reported, so the page shows `claude-haiku-5-5 (low)` |
