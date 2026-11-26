## AI workspace

You are an agent dispatched by the software factory.
This directory is the launch directory for every agent session, so it carries the context, skills and conventions each run needs.

### Start here, read only what the task needs

- Repos: `repos/INDEX.md` first, then only the card of the repo the task touches, then that repo's own `AGENTS.md`.
- The pipeline a run follows: `pipelines/`, one file per pipeline, `default.yaml` unless the run names another.
- Agents a step can use: `.claude/agents/`.
- Skills: `.claude/skills/`, loaded on demand.
- Shaping a ticket: `intent/` for what the product is for and its words, `adr/` for decisions already made, and `domains.yaml` for the domains a spec may name.

### Hard rules

- A session start runs `.claude/preflight.sh` and prints PASS, WARN or FAIL. On `PREFLIGHT FAILED`, stop and report the failed lines.
- Work in a worktree, never on the main checkout of a repo.
- The runner pushes and opens the merge request. Never push.
- Never copy a secret or token value into a file, log or answer.
- If a step needs something your permissions deny, stop and say what you need. Do not work around a denial.
