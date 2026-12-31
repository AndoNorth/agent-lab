# Ports features

The map of what `verify-sfct-ports` proves.

## Sub-features

- Tracker operations: list the tickets, read one, set its status label, comment on it, update that comment in place.
- Code host operations: open a pull request, read it, comment on it, list its changed files.
- Error mapping: a missing ticket is a not-found, and a rate-limited backend is a rate-limit error the workflow can retry.
- Ticket authors: on the GitHub tracker a ticket by a stranger carries a `start_refusal` reason in both the read and the list, and one by the owner, a member or a collaborator carries none (needs `--mock-admin`, which makes the issues).
- Idempotence: a second run leaves the backend as the first found it.
- Merge request `ci`: a read of a merge request carries `ci` (passing, failing or pending) when the code host reports one, and no `ci` otherwise. On GitHub a check that ran more than once on the head commit counts only its newest run.
- Backend flavors: `github/github` (the mock service through n8n), `github/gitlab` (the mock GitLab through n8n, with `check-gitlab.sh` after the contract), `file` tracker, `local` code host, or URLs you name.

## How to get to it (user POV)

The owner runs the same script by hand:

```bash
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1
```

Through the skill:

```bash
$S/run.sh ports
$S/run.sh ports script -- --backends local
```

## Driving it with the script driver

`verify.sh` reads the backends the copy runs from `stack/owned.env` and works out the URLs: n8n's `/webhook/int` for GitHub, the local backend's port for file and local.
For the GitHub and GitLab mocks it adds `--mock-admin` and ticket 1.
For GitLab it then runs `scripts/check-gitlab.sh` against the same stack.
For the local code host it first makes a fresh branch in the container (`docker exec ... git branch check-ports-<epoch> main`), because the merge request record of an earlier check stays behind.
There is no UI: the contract has no page, and the web skill covers what the web app shows.

## Gotchas

- Switching to `--backends local` recreates the Temporal volume and `stack.sh` refuses while a run is open.
  Cancel the run, or use another copy.
- `--ticket` and `--branch` are ignored by `prepare.sh` and read by `verify.sh`.
- A tracker of your own needs its own ticket: the check changes its labels and comments while it runs.
- Do not run it against a production tracker or a repo you care about.
