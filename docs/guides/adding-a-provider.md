# Adding a provider

Four things are swappable in the ticket-to-MR agent, and each is chosen by one configuration value, not by code.
This page is the bar a provider has to clear before it becomes a built-in, and the extension point for one that does not.
The design is in [the ticket-to-MR spec](../superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md), section Providers.

| Provider kind | Setting | Built in today | Extension point |
|---|---|---|---|
| Tracker | `SFCT_TRACKER_BACKEND` | `github`, `file` (a json or yaml file, no account), `jira` (read-only, through `acli`, opt-in by label) | Any HTTP service that implements the tracker operations, named by `SFCT_TRACKER_BASE_URL` |
| Code host | `SFCT_CODEHOST_BACKEND` | `github`, `gitlab`, `local` (a bare repo, no account) | Any HTTP service that implements the code host operations, named by `SFCT_CODEHOST_BASE_URL` |
| Agent harness | `SFCT_HARNESS` (the default) | `fake`, `claude_code` (`local` is planned, not built yet) | A Python class that implements the adapter contract, named as `SFCT_HARNESS=module:factory` |
| Model | `SFCT_MODEL_PLAN`, `SFCT_MODEL_IMPLEMENT`, each `provider/model` | `ollama/<tag>`, `mock/<name>` | A row in the provider table of `python/providers/model.py` |

The web app, wrapper, Temporal workflow and activities never learn which provider is in use.
Nothing provider specific crosses the contracts below.
The tracker, code host and model are read at deploy time from the compose env, so a swap is an env change and a restart.
The harness and model are also picked per run, from a short list the deployment configures.
The four kinds are independent, so any combination works.

## Tracker and code host

A tracker and a code host are ports, and a backend is whatever answers their operations.
The operations, the read-only tracker, the error contract, the bar a backend has to clear and the listing cache are in [workflows/backends/README.md](../../workflows/backends/README.md).
Each built-in backend describes itself where its code lives:

- `github` and `gitlab` are n8n folders in `workflows/backends/`, covered by the same page.
- `file` and `local` are [python/local_backend/](../../python/local_backend/README.md).
- `jira` is [python/jira_tracker/](../../python/jira_tracker/README.md).

To add one, copy the shortest model that fits (`local_backend` for a service, the `github` folder for n8n workflows), make `./scripts/check-ports.sh` pass, and add a README beside it.

## Agent harness

The harness edits the workspace and says what happened.
It never touches git or the network: the runner clones, branches, commits and pushes, and it gives the harness an environment with no git token and no integration key.

```python
class Harness(Protocol):
    async def run(self, inp: AdapterInput) -> AdapterOutput: ...
```

`AdapterInput` carries the workspace path, the task (ticket, approved plan, optional reviewer feedback), the limits (`max_tokens`, `timeout_s`), the model, the model base URL, a progress callback, the restricted environment, a `trace` callback and the unprivileged `run_as` user.
`AdapterOutput` carries the outcome (done, needs input, failed or interrupted), a summary, token usage, the number of model turns and a log tail.
`python/agent_runner/harness/__init__.py` has the definitions, and `fake.py` is the reference: it applies a canned patch from `seeds/canned-patches/`, so a run needs no model.
`claude_code.py` is the real one.

An adapter also reports what the agent did, in the neutral trace the run page shows.
For each tool the model calls it calls `inp.trace(TraceEntry(kind="tool_call", tool=..., category=..., summary=..., args=...))`, and for each answer `TraceEntry(kind="tool_result", ..., result=..., ok=..., ref=<seq of the call>)`.
The runner numbers, truncates and redacts the entries, so an adapter only maps its own events.
`category` is one of `read`, `edit`, `write`, `bash`, `search` or `other`, and `summary` is one short line such as `Edit src/acme/billing.py`.
A harness that spawns a process starts it in its own process group and kills the group on cancel or timeout, with `inp.run_as` as its user when that is set.

The runner refuses to start a job while the environment holds a Claude subscription token, or a real Anthropic key next to a non-Anthropic `SFCT_MODEL_IMPLEMENT` (`python/agent_runner/guard.py`).
A new adapter does not change that, and it must not read credentials from anywhere but `inp.env`.

To use a harness of your own, set `SFCT_HARNESS=module:factory` for the runner, where `factory()` takes no arguments and returns an object with that `run` method.
A harness becomes a built-in when it:

1. has a non-interactive run mode and takes its prompt through stdin or a file;
2. has a tool allow-list, so it never waits on a permission prompt;
3. authenticates through the environment it is given;
4. returns a machine readable result with token usage;
5. passes the same adapter contract tests as `fake` (`python/tests/runner/test_harness.py`), and maps its events onto the trace (`python/tests/runner/test_claude_code.py` shows how to test that against a fake binary).

The harnesses have three names:

| Name | What it is |
|---|---|
| `fake` | Canned patches, no model. |
| `local` | Planned, not built yet. Claude Code wrapped around a local Ollama model. Today `claude_code` is the only built-in name, and it covers the Ollama path. |
| `claude_code` | Claude Code on Claude through an API key, never a subscription. |

`local` and `claude_code` will share one adapter (Claude Code 2.1.301, pinned in the runner image), and the name will pick the model path.
`claude_code` takes a hosted Claude model by env only: `SFCT_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5` and `ANTHROPIC_API_KEY`.
`tool_loop` stays a reserved name, not built, because Claude Code drives the default local model.

## Model

A model is one string, `provider/model`, such as `ollama/gemma4:e2b`.
`SFCT_MODEL_PLAN` is used by the plan call and `SFCT_MODEL_IMPLEMENT` by the harness, so the two phases can use different providers.
`python/providers/model.py` has `resolve_model`, which parses the string into the provider, the bare model id, the upstream URL and the key variable, and `require_model_keys`, which stops the worker at startup with a message naming the missing variable instead of failing mid-run.
Neither phase calls a model directly: `int-llm-plan` and the harness runner send the full `provider/model` string to the inference gateway, which resolves it with the same `resolve_model`, forwards the call, counts the tokens and enforces the budget and the shared rate limit.
So a new provider row needs no change in n8n or the runner, and the model keys live only on the gateway (see [Guardrails and the Dev drawer](dev-env-setup.md#guardrails-and-the-dev-drawer)).

A model becomes a built-in when it speaks the Anthropic Messages shape (or is wrapped to), reports token usage, and stops generating when the connection closes.
Ollama serves that shape at `/v1/messages`.
Keys and hosts live in the gitignored `.env`, never in a compose file.

## A candidate that fails the bar

It is not forbidden.
It runs through the extension point, outside the built-in set.
