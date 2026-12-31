---
name: verify-sfct-ports
description: Prove a tracker and a code host behave as the port contract says, through n8n, on the isolated mock stack or against a backend you name. Use after changing a tracker or code host operation, an int-* workflow, a backend under workflows/backends/, the file or local backends, or the contract in the port docs. Wraps scripts/check-ports.sh. Needs verify-sfct-shared.
---

# verify-sfct-ports

The tracker and code host operations are the contract the run workflow depends on, so every backend has to answer them the same way.
This skill runs `scripts/check-ports.sh`, which speaks only the neutral operations, against the backends of the isolated copy.
Read [verify-sfct-shared](../verify-sfct-shared/SKILL.md) first for the stack, the evidence and the rules.

## When to use

- You changed an `int-*` workflow, a backend under `workflows/backends/`, the local backend service, or the contract.
- You are adding a tracker or a code host (see `docs/guides/adding-a-provider.md`): this is the bar the new backend must pass.

## Run

```bash
S=.claude/skills/verify-sfct-shared/scripts
$S/run.sh ports                                   # mock tracker and code host, through n8n
$S/run.sh ports script -- --backends local        # file tracker and local code host
$S/run.sh ports script -- --codehost gitlab       # GitHub tracker, GitLab code host (the mock GitLab), plus check-gitlab.sh
$S/run.sh ports script -- --tracker-url <url> --codehost-url <url> --ticket <id> [--branch <name>]
```

It takes seconds once the stack is up.
`--tracker-url` and `--codehost-url` mean "this backend is already running": nothing is started, and `--ticket` must name a ticket that exists there.
The check relabels that ticket and puts it back, and leaves one comment with a fixed marker that a later run updates in place.

## What it covers

Every port operation, as `check-ports.sh` runs it: list and read tickets, relabel, comment (and update in place), the error mapping (not found, rate limit), the author check of the GitHub tracker (a stranger's ticket carries `start_refusal`, an owner's, member's and collaborator's does not), and the pull request operations (open, read, comment, list files).
The rate-limit mapping uses failure injection, so it runs on the mock service only.
On the GitLab code host it also runs `scripts/check-gitlab.sh`: the pipeline status as `ci`, the merge request states, notes updated in place (including two simultaneous first writes), the tree and raw file endpoints, and GitLab's errors, read back from the mock GitLab directly.
The map is in [features/README.md](features/README.md).

## Evidence

`$SFCT_VERIFY_EVIDENCE_DIR/ports/<run-id>/transcript.log` holds each `ok` and `FAIL` line of the check.
The last line of the check says how many checks ran.
In a PR the proof is the pasted `run: ports PASS` line with its check count, see [reporting-evidence.md](../verify-sfct-shared/reporting-evidence.md).

## When it fails

The failing line names the operation, what the contract expects and what the backend returned.
Fix the backend, not the check, unless the contract itself changed.
