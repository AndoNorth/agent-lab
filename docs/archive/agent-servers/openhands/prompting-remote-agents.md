# Prompting: extra args for conversations on the remote agent-server

Covers [`setup-remote-oh.md`](./setup-remote-oh.md) /
[`connect-to-remote-oh.md`](./connect-to-remote-oh.md)'s
`POST /api/conversations` call in more depth: what else you can set besides
`workspace.working_dir` and `agent.acp_command` — model choice, extra CLI
args, tool access, and how (or whether) something like `AGENTS.md` gets
picked up.

Everything below is read straight from the running agent-server's own
`GET /openapi.json` (fetched through the tunnel, `agent-server==1.38.0`) —
not from memory or the upstream docs site, which may describe a different
version. **Re-fetch and re-check before trusting any of this against a
different `agent-server` version:**
```bash
curl -s "$OH_BACKEND/openapi.json" -H "X-Session-API-Key: $OH_KEY" \
  | python3 -m json.tool > openapi.json
# then look at components.schemas.StartConversationRequest and .ACPAgent-Input
```


## Working directory — not fixed to any "OpenHands host dir"

`workspace.working_dir` in the conversation-create body (see
`connect-to-remote-oh.md` step 3) is a **plain path on the agent-server
host's filesystem** — `LocalWorkspace` "operates on the host filesystem"
directly. Nothing about it is special to OpenHands: any path the OS user
running agent-server can read/write works, same as running `claude`
yourself in that directory.

**It doesn't need to pre-exist.** Verified live: our test conversation used
`.../workspaces/openhands-test`, which had never been created —
`mkdir -p` in setup only created the parent `workspaces/` dir — and
agent-server created the subdirectory itself at conversation-creation time.


## Model selection — `agent.acp_model`

```json
"agent": { "acp_model": "sonnet" }
```
"Model for the ACP server to use (e.g. 'sonnet' or 'gpt-5.5'). Applied via
the protocol — `set_config_option(model)` for configOptions-based servers
(codex, claude), else `set_session_model`. If None, the server picks its
default." `None` (the default, and what our setup used) means Claude Code
picks whatever it would pick if you ran it yourself with no `--model` flag.
The accepted values are whatever the underlying CLI accepts — this wasn't
independently verified against `claude-agent-acp`'s actual model list this
session.


## Extra CLI args to the ACP subprocess — `agent.acp_args`

```json
"agent": {
  "acp_command": ["npx", "-y", "@agentclientprotocol/claude-agent-acp"],
  "acp_args": ["--some-flag", "value"]
}
```
"Additional arguments for the ACP server command." Not exercised this
session — treat as a lead, not a verified recipe, and check what
`claude-agent-acp` itself accepts before relying on a specific flag.

Related fields on the same `agent` object, not tested live either:
- `acp_session_mode` — defaults to `bypassPermissions` for
  `claude-agent-acp` (auto-detected); set explicitly to override.
- `acp_resume_session_id` — resume a specific prior ACP session instead of
  starting fresh. Treated as a secret on the wire (redacted by default).
- `acp_prompt_timeout` (default 1800s) / `acp_startup_timeout` (default 90s)
  — idle vs. hard-deadline timeouts; worth raising for a long-running task.
- `acp_isolate_data_dir` — off by default; turn on if you ever run several
  conversations against the *same* sandbox/HOME concurrently (they'd
  otherwise race on one set of CLI auth/config files).


## What tools the agent has access to

For the ACP path specifically (Claude Code, Codex, Gemini CLI), the tools
come from the CLI itself, not from OpenHands: `setup-remote-oh.md`'s own
"How the agent actually executes" section confirmed agent-server always
launches `claude-agent-acp` with `--tools default` — the real Claude Code
CLI toolset (`Bash`, `Read`, `Write`, `Edit`, `Glob`, `Grep`, `WebFetch`,
etc.), same as an interactive `claude` session on that box.

The `agent.tools` / `agent.mcp_config` / `agent.filter_tools_regex` /
`agent.include_default_tools` fields exist on the same schema (they're
inherited from a shared `AgentBase`), and `mcp_config` in particular looks
like it ought to let you add MCP servers as extra tools:
```json
"agent": {
  "mcp_config": {
    "fetch": { "command": "uvx", "args": ["mcp-server-fetch"] }
  }
}
```
**Whether any of these four actually reach an ACP subprocess was not
confirmed this session** — `/server_info`'s own tool list is documented as
belonging to OpenHands's *native* agent kind, not ACP, which is a reason to
suspect they're inert for `ACPAgent`. Test empirically (create a
conversation with `mcp_config` set, ask the agent to use the MCP tool) before
depending on it.


## AGENTS.md / project instructions

Two independent mechanisms can feed this in — they're not the same thing
and don't require each other.

**1. Claude Code's own native project-settings loading (already on, no
extra args needed).** `setup-remote-oh.md` confirmed agent-server launches
the ACP subprocess with `--setting-sources=user,project,local` — the exact
same setting sources a normal `claude` login reads. A `CLAUDE.md` at
`workspace.working_dir` (or `AGENTS.md` symlinked to it, the convention this
environment's `folder-specific-claude-and-agents-md` skill sets up) gets
picked up automatically, same as running `claude` there yourself. Nothing
in the conversation-create body affects this — it's purely a property of
what's on disk under `working_dir` when the ACP subprocess starts.

**2. OpenHands's own `agent.agent_context` (`AgentContext`) — cross-agent,
and works even with no file on disk.** This is OpenHands-level and is
tagged `acp_compatible: true` on every field below, so (unlike the
tools/MCP fields above) these are documented as actually reaching ACP
agents, not just the native one:

- `load_project_skills` (bool, **default `false`**) — "automatically load
  project skills from the conversation workspace (e.g. `.openhands/skills/`,
  `AGENTS.md`)." Resolved lazily on the first message once the workspace
  path is known; a project skill found this way overrides any same-named
  skill you passed explicitly. This is the one to set `true` if you want
  OpenHands's own mechanism to also read `AGENTS.md` — mainly useful for
  ACP agents that don't natively read `CLAUDE.md`/`AGENTS.md` themselves
  (Codex, Gemini CLI); for Claude Code it's largely redundant with
  mechanism 1 above.
- `skills` (array) — inline skill content directly in the API call, no file
  required at all:
  ```json
  "agent_context": {
    "skills": [
      { "name": "AGENTS.md", "type": "repo",
        "content": "Always run `just test` before finishing." }
    ]
  }
  ```
- `system_message_suffix` / `user_message_suffix` — append fixed text to
  the system prompt / every user message.
- `load_user_skills` / `load_public_skills` (both default `false`) — pull
  from `~/.openhands/skills/` or OpenHands's public skills repo.

None of `agent_context`'s fields were exercised live this session — the
`acp_compatible` tagging in the schema is the evidence they apply to ACP
agents, not an end-to-end test.


## Other useful fields on the conversation-create body

Beyond `workspace`/`agent`, `StartConversationRequest` also takes:

- `initial_message` — seed the first user message (and, with the
  message's own `run: true`, kick the agent off) in the same call that
  creates the conversation, instead of a separate `POST .../events`.
- `secrets` — inject `StaticSecret`s (like `CLAUDE_CODE_OAUTH_TOKEN`) right
  in the create call, instead of the separate `POST .../secrets` call
  `connect-to-remote-oh.md` walks through. Same effect, one less round
  trip — that doc's two-step version is still the clearer one to read
  first, but this is a legitimate shortcut once you're scripting it.
- `max_iterations` (default 500) / `stuck_detection` (default true) —
  loop-prevention knobs.
- `worktree: true` — if `working_dir` is already inside a git repo, gives
  this conversation its own `git worktree` under
  `/tmp/conversation-worktrees/<conversation_id>/<project>` instead of
  sharing the checkout — directly relevant to `setup-remote-oh.md`'s own
  multi-user warning about concurrent conversations stomping one shared
  checkout.
- `parent_conversation_id` — link a new conversation as a child of an
  existing one (must share its workspace) — for forking/sub-conversations.
- `tags` — arbitrary lowercase-key string tags for your own bookkeeping.


## Example: pulling several of these together

```bash
curl -s -X POST "$OH_BACKEND/api/conversations" \
  -H "Content-Type: application/json" -H "X-Session-API-Key: $OH_KEY" \
  -d '{
    "workspace": {"kind": "LocalWorkspace", "working_dir": "/home/ando/.openhands/agent-canvas/workspaces/myproject"},
    "worktree": true,
    "agent": {
      "kind": "ACPAgent",
      "acp_command": ["npx", "-y", "@agentclientprotocol/claude-agent-acp"],
      "acp_model": "sonnet",
      "agent_context": {
        "load_project_skills": true,
        "system_message_suffix": "Always run the test suite before declaring done."
      }
    },
    "secrets": {"CLAUDE_CODE_OAUTH_TOKEN": {"kind": "StaticSecret", "value": "<your token>"}},
    "initial_message": {"role": "user", "content": [{"type": "text", "text": "Fix the failing test in src/foo.test.ts"}], "run": true}
  }'
```
