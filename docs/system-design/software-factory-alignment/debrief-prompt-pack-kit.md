# Prompt Pack Kit 1.1.0 debrief

Full debrief (HTML, night theme): `/home/ando/workspace/firstmate/.lavish/debrief-prompt-pack-kit.html`
Kit read: `/home/ando/workspace/firstmate/data/sf-kits/prompt-pack-kit` (plain folder, read-only, 101 files).

## Summary (10 lines)

1. The kit teaches Claude Code to turn a project into a "prompt pack": a master plan plus numbered prompts that subagents run in dependency order.
2. A build session investigates, interviews the user, writes the prompts and test-reads them cold; a fresh run session follows `RUN.md` and writes `run/RESULTS.html`.
3. It holds 5 skills (prompt-pack, pack-interview, pack-prompt-writer, prompt-pack-run, visual-report), one CLI (`pack.py`, 901 lines, stdlib), an installer, 7 templates and 2 examples. No hooks, no agent definitions.
4. I ran `pack.py lint/plan/next/mark/status/overview` on a scratch copy of `examples/wordfreq`: all pass; three lint mutations (missing Acceptance, overlapping writes, block-style YAML list) were caught.
5. There are no unit tests for `pack.py`, `install.py` or the report scripts; `lint` on a pack is the only safety net.
6. The runtime is Claude-Code-only (Agent tool with model/effort/isolation, AskUserQuestion, SendMessage, `claude -p`, hard-coded model aliases).
7. `visual-report` carries one team's private notes (customer RFI, Jira, another repo's paths) and the kit has no licence file: do not copy it into a shared repo.
8. The field lessons rest on one deterministic maze demo, run about a dozen times.
9. Verdicts for the factory: 3 adopt, 7 adapt, 5 skip. Take the checklists and rules, not the runtime (it clashes with "Temporal owns durable runs").
10. Best picks: evidence re-check rule (issue #67), worker loop-bound and forbidden-verb lines (`workspace-template/.claude/agents/worker.md`), a template sync script modelled on `install.py`, L6 as support for issue #151.

## What I did

- Read every top-level doc, all five `SKILL.md` files, `RUN.md`, `pack.py` (structure, lint, mark, state), `install.py`, the field lessons, rehearsal guide, coverage map, model routing and prompt checklist, the wordfreq example and the maze-race README.
- Read in this repo: `ARCHITECTURE.md`, `docs/glossary.md`, `docs/system-design/sdlc/README.md` and `artifacts.md`, `evidence-scoring.md`, `pipeline-driven-workflow.md`, `close.md`, `workspace-template/` (README, AGENTS.md, agents, pipelines), `evals/harness-bench/README.md`, `scripts/`, and the open issues (`gh-axi issue list -R AndoNorth/ai-atm-n8n`; bodies of #26, #67, #73, #116, #150, #151).
- Exercised the kit on a copy in the session scratchpad (`.../scratchpad/kit/`), never in the kit folder.

## Evidence (commands)

- `python3 -I .../wf/tools/pack.py lint wf --stage ready` -> `4 prompt(s), 0 error(s), 1 warning(s)`, `RESULT=lint-ok`.
- `pack.py plan wf` -> 3 waves (P01; P02,P03; P04), `RESULT=plan-ok`. `pack.py next wf --json` -> P01 only. `mark wf P02 running` while P01 pending -> `refused: P02 depends on P01, not done yet`, `RESULT=mark-failed`.
- Mutations: delete `## Acceptance` -> `ERROR prompts/P03_tests.md: section '## Acceptance' missing`; same-wave writes overlap -> `ERROR wave 1: P02 and P03 both write wordfreq/cli.py`; `depends_on:` as a YAML block list -> frontmatter rejected, `depends_on names unknown prompt P03`.
- `python3 -I skills/visual-report/scripts/report_check.py examples/wordfreq/PACK_OVERVIEW.html` -> `REPORT_CHECK=ok`.
- `python3 -I install.py --target <scratch> --dry-run` -> five `would install`, `RESULT=install-ok`.
- `find . -name '*test*'` over the kit -> only two lesson notes, no test code.
- `grep` for private context: `navcanada` 1 file, `jira` 14 files, `LocalContext` and "the operator" throughout `skills/visual-report/`; no LICENSE or NOTICE file.
- Key citations: `skills/prompt-pack/tools/pack.py:28` (model aliases), `:35` (15 minute live warning), `:217-222` (atomic state write, no lock), `:573-610` (mark); `skills/prompt-pack/templates/RUN.md:28` (resume check), `:68-90` (worker footer), `:127-135` (evidence re-check); `skills/visual-report/SKILL.md:13` (kit note admitting private context); `examples/maze-race/README.md:49` (Windows-first prompts); `examples/maze-race/eval/sim_team.py:5` (IndexError without args).

## Not done

- The page was not looked at in a rendered browser: the shared `chrome-devtools-axi` bridge returned `BRIDGE_NOT_READY`, and I did not start another browser. `check.sh` passes (`result: pass`, 10 checks).
- The kit's full maze-race simulation and the live pack run were not run (they need Claude Code agents and a spend).

## Recommendation

Do not install or vendor the kit. Pull in the small items marked adopt (three one-line or one-paragraph edits to existing docs and the worker agent), then decide on the seven adapt items as part of issues #67, #26, #150 and #73. The cross-kit concept map and issues are with the `sf-kit-alignment` scout, so I filed nothing. No shipping work follows from this scout, so no promotion is needed.
