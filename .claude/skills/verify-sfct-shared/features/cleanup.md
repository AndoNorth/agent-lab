# Cleanup

## Sub-features

- Stopping the isolated stack this skill started, through `scripts/stack.sh <profile> down`.
- Stopping the web app (its whole process group) and the chrome-devtools-axi session.
- Optionally removing the volumes of the copy (`--volumes`), but not the `agent-lab-checkout<suffix>` volume that records its checkout.
- Keeping the evidence, always.

## How to get to it (user POV)

The owner runs `./scripts/stack.sh mock down`.
Here:

```bash
$S/cleanup.sh               # stop the stack, the web app and the browser session
$S/cleanup.sh --keep-stack  # stop only the web app and the browser session
$S/cleanup.sh --volumes     # also remove the copy's Docker volumes
```

## Driving it with the harness

Run it when the work is done, not between domains: a running copy is reused, which saves about 30 seconds a run.
It stops a stack only when `stack/owned.env` records it, and removes the record after.
Afterwards `docker ps` shows no container of the suffix, and `$SFCT_VERIFY_EVIDENCE_DIR/<domain>/latest` still opens.

## Gotchas

- It never stops a stack by name or by port alone.
  With no record it prints `cleanup: no stack started by this skill for <suffix>`, or `... exist but this skill did not start them, left alone`, and stops nothing.
- The web app is stopped only when the pid in its pidfile is a process group leader that this skill started.
- `--volumes` deletes the copy's database and Temporal history, so the next launch starts from nothing.
- Without `--volumes` the volumes stay for the next launch.
  With or without it the images the stack built and the record of its checkout stay.
  Once the checkout is deleted, `prune-stale.sh`, which every `launch.sh` runs, removes what is left.
