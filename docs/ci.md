# CI

> `.github/workflows/ci.yml` runs on every pull request and every push to `main`.
> It uses no secret and has read-only permissions (`contents: read`), and the mock stack runs on dummy tokens and a canned LLM, so it needs no network model and no account.
> Each job runs the same commands as the local ones in [dev-env-setup.md](dev-env-setup.md), so a red check reproduces on your machine.

The check names a pipeline step can wait for are `Python tests`, `Web tests, lint and build` and `Mock stack checks`.
They are reported on the PR as ordinary check runs (`gh-axi pr checks`, `gh-axi run list`).
Making them required in branch protection is a separate decision for the repo owner.

## Run each job locally

Needs the tools from [repo-setup.md](repo-setup.md#prerequisites).

**Python tests**

```bash
cd python && uv run --frozen pytest
```

**Web tests, lint and build**

```bash
cd web && vp install && npm test && npm run lint && npm run build
```

**Mock stack checks**

```bash
RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1 --mock-admin http://localhost:8000/_admin
./scripts/check-ticket-agent.sh
RATE_CAP_PER_HOUR=50 ./scripts/check-guardrails.sh

RATE_CAP_PER_HOUR=50 TRACKER_BACKEND=file CODEHOST_BACKEND=local ./scripts/stack.sh mock up
./scripts/check-local-backends.sh
```

The checks start more runs an hour than the default run-start cap of 5, so the stack is brought up with `RATE_CAP_PER_HOUR=50`.
`check-guardrails.sh` also stops the worker for about two minutes to show the offline state, and its last section brings the stack up with a low cap and then back, so run it with `RATE_CAP_PER_HOUR=50` in the environment.
This job needs the env files and an n8n API key first, see [dev-env-setup.md](dev-env-setup.md#3-ticket-agent-stack-and-profiles).
CI has no setup wizard, so it creates the owner and the key with `scripts/bootstrap-n8n-owner.sh` against a fresh n8n, and `scripts/stack.sh` then deploys the workflows with it.
Do not run that script against an n8n you use: it only works on an instance with no owner yet.

If another stack holds the default ports, run a second copy with `STACK_SUFFIX`, see the header of `scripts/stack.sh`.

## Pinned actions

Actions are pinned to a commit SHA with the release in a comment, and each release is at least two weeks old when pinned.
Bump them by hand, one at a time, after checking the release notes.
