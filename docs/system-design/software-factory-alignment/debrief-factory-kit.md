# Debrief: software factory kit v1.2.1

HTML debrief (open this first): `/home/ando/workspace/firstmate/.lavish/debrief-software-factory-kit.html`
It passes `artifact-house-style/check.sh` (10 checks, 0 failed). It was not looked at in a rendered browser: `chrome-devtools-axi open` failed twice with `BRIDGE_NOT_READY` (the attached Chrome target has gone away).

## Summary (10 lines)

1. The kit (`/home/ando/workspace/firstmate/data/sf-kits/software-factory-kit`, 314 files) installs a file-based station-and-gate software factory into a git project, driven by Claude Code hooks, agents and skills.
2. State is plain files under `.factory/`, tools are stdlib Python (30.8k lines in `payload/`), there is no database, no workflow engine and no Temporal or n8n.
3. Stations: audit, plan, queue, implement, build, test, quality, verify, test plan, review, land, merge, closeout. People keep queueing, design decisions, merge and QA.
4. Inventory: 9 hooks, 20 skills, 4 agents, 3 charters, 14 worker prompts, 21 docs, 4 examples, ~25 payload tool groups.
5. Quality: 881 tests in 68 files. On plain `python3` 8 files fail (21 tests) because the run command is `python ...`; with a `python` shim 7 of them pass. One real portability bug remains: `payload/usagelib.py:43` `project_slug` with a Windows path (`tests/test_usage.py::test_default_dir_slug_rule`).
6. Mutation runner works: `mutate.py run tests/mutations/billing.json` killed 4 of 4 mutants in a scratch copy.
7. Fragile or Claude-Code-specific: all 9 hooks parse Claude Code hook JSON, launch is `claude -p --output-format stream-json`, floor liveness uses undocumented `~/.claude/sessions` and `CLAUDE_CODE_SESSION_ID`, hand-rolled lock files with time-based stale takeover, 131 `except: pass`, README still says 1.1.0 while VERSION says 1.2.1.
8. Conflicts with our rules: the kit worker pushes and opens the PR (`templates/prompts/deliver.md:6-8`) and inherits the machine git login, where our runner commits and agents hold no keys; its dispatcher and dashboard duplicate Temporal and the web app.
9. Consolidation verdicts: 1 adopt (`mutate.py`), 13 adapt, 7 skip. Top five: mutate.py, survey and manifest install for `workspace-template/`, test baseline plus vanished-check rule for the Execute phase, review boards data model for the approve_mr gate, `doccheck.py` with a repo ignore list (trial run gave 208 findings, mostly noise).
10. Nothing was installed, no repo file changed, no issue filed, nothing pushed. Details, evidence and file:line citations are in the HTML.

## What I did

- Read the kit `README.md`, `START_HERE.md` and `VERSION` myself, then ran five read-only lens agents: core stations/gates/hooks, automation layer, content (skills, agents, templates, docs), tests and quality, and this repo's factory (ARCHITECTURE.md, glossary, system-design, `gh-axi issue list`, 16 open issues).
- Opened a sample of citations by hand and they held: `README.md:3`, `VERSION:1`, `payload/launcher.py:385-404`, `templates/prompts/deliver.md:6-8`, `payload/usagelib.py:43`, `payload/factory.py:230-240`, repo `python/agent_runner/jobs.py:321-335`, `python/ticket_agent/workflows.py:17-22`, `workspace-template/.claude/hooks/deny-dangerous.sh:27`, `docs/system-design/pipeline-driven-workflow.md:17`.
- Tests ran only in a scratch copy under the session scratchpad: `python3 tests/test_kit.py`, then each `tests/test_*.py` in its own process under `timeout 240`, then the 8 failing files again with a `python` shim first on PATH, `mutate.py anchors` and `mutate.py run tests/mutations/billing.json`.
- Trial of `templates/skills/factory-docs/doccheck.py` (copy in scratchpad, `python3 -I`) against `ARCHITECTURE.md`, `docs/system-design/**`, `docs/guides/*.md`, `docs/glossary.md`: `RESULT=docs-dangling`, 208 findings, e.g. `ARCHITECTURE.md:82 run-takeover.md` (sibling-doc shorthand), `docs/glossary.md:13 domains.yaml` (workspace names). `git status` of the worktree stayed clean.

## Corrections worth knowing

- Repo lens said the hc dispatch harness is `python/agent_runner/hc_dispatch.py`; the real path is `python/agent_runner/harness/hc_dispatch.py` (the HTML cites only paths I opened).
- The kit README says "Version 1.1.0" and omits 1.2.x; `docs/UPGRADING.md:1` is 1.2.1.
- `docs/OPERATIONS.md:155` names Pass and Floor dashboard tabs that `payload/dashboard.html:621-629` does not list (unconfirmed, may be embedded in other views).

## Not done / risk

- No rendered-page check of the HTML (browser bridge down).
- Repo "exists or not present" calls lean on the repo lens and issue titles for the web UI; not every repo file was read.
- Whether `approve_mr` in our workflow already pins the head commit was not verified.
- Guard pattern lists (kit versus `dangerous-patterns.txt`) were not diffed.

## Recommendation

Take `mutate.py` first (smallest, no design needed), then plan the workspace-template upgrade path on the survey and manifest pattern, and fold a test baseline into the Execute phase design. Do not install the kit or take its dispatcher: it is a second control plane and its deliver step breaks the runner-commits rule. No work here ships by itself; each adapt row needs a design or issue, which the other scout (`data/sf-kit-alignment`) is drafting.

## Captain calls

None open. The adopt and adapt verdicts are recommendations for the debrief review, not gates on running work.
