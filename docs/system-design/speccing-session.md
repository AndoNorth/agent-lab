---
status: draft
date: 2026-12-30
updated: 2026-12-30
issues: [231]
scope: [workflow, runner, web, workspace]
---

# The interactive speccing session

The design of the Interactive speccing epic: how a person and the shaper turn a ticket into a spec made of decisions and diagrams, and how that spec reaches a pipeline.
It grows the shape phase in [sdlc/shape.md](sdlc/shape.md), and the artifacts it writes are in [sdlc/artifacts.md](sdlc/artifacts.md).
It is piece 0 of the Interactive speccing epic (#231), so it changes no code; the later pieces build it (see [Build stories](#build-stories)).

## Problem

Stage 1 shaping works, but it puts every decision to the person.
The shaper writes `decisions.json` with at most 10 open decisions, a person answers them in up to 3 rounds, and the agent never answers one itself (`python/agent_runner/artifacts.py` refuses a decision closed with no answer).
On a large ticket the 3 rounds go on small calls, and the calls that matter are not told apart from the ones that do not.
The spec itself is one markdown file that a person reads beside the cards, with no diagrams of its own and no way to compare it across rounds.

Three things the captain asked for shape this page:

- The session should work like Infinitary's decision cards: a spec composed of diagrams and decisions, each decision with tradeoffs and a recommendation.
- It should show a few decisions first, let the agent make the smaller ones, and keep every one so a person can review the full list and explore the rest.
- A person may choose the spec template, either the decision-card style or the formal superpowers spec, and every template ends as one structured spec that a pipeline reads.

## Goals

- One `spec.json` contract that every template writes and `implement` reads.
- Three decision tiers, `ask`, `agent` and `fact`, with ratings the engine uses to choose what reaches the person first.
- Must-ask rules that no rating can override.
- Two templates chosen at Start: decision cards, and the superpowers spec.
- Diagrams as part of the spec, each a `.drawio` and `.drawio.svg` pair.
- Every round kept as a version of the spec, so a person can compare them and know when to finalize.
- Spec-only runs, which end at an approved spec that a later run starts from.

## Non-Goals

- Product code, and anything in `workspace-template/`. The pieces below build it.
- Mid-session questions from the agent to the person (#116), which reuses this decision shape later.
- The board's Waiting on you column (Factory UX, #182). It links to the gate this epic builds.
- Run record export (#114) and the shape allowance (#149).
- A diagram editor in the web app. A person changes a figure in the session with words only.
- Switching template in the middle of a run. It is an open question below.
- The plan breakdown for the superpowers template. The `implement` step plans from the approved spec, as the shaped pipeline does now.

## How a session works

![A session, from ticket to approved spec](../diagrams/05-speccing-session.drawio.svg)

1. The shaper lists every decision it sees for the ticket and rates each one.
2. The engine scores the ratings, sorts, and cuts: the decisions above the floor, at most N, are asked, and the rest are decided or settled.
3. The person answers the asked decisions. The shaper folds the answers in, writes the next version of the spec, and re-ranks.
4. The person may open the full list at any time, filter it by tier, and reopen any decision into the next round.
5. Approving the spec binds the agent's calls and hands `spec.json` to the next step.

The round cap stays at 3, and the shaper re-ranks after each round.
Nothing is taken by a deadline: a decision stays open until a person answers it or approves the spec with the agent's call standing (the alignment report in PR #180 recommends against a question clock that takes the recommendation).
The one exception is a must-ask decision, which a person's approval never binds (see [Must-ask rules](#must-ask-rules)), and which only auto mode may accept.

## Decision tiers

| Tier | Who settles it | What it must carry | Shown to the person |
| ---- | -------------- | ------------------ | ------------------- |
| `ask` | The person | Options, tradeoffs, a recommendation and a one-line reason | First, as cards |
| `agent` | The agent | Options, tradeoffs, a recommendation and a one-line reason; its answer is its recommendation | In the full list |
| `fact` | The ticket, the code, an ADR or an intent entry | A citation: the ticket, a `file:line`, an ADR or an intent entry | In the full list |

The agent tier reverses the glossary rule that the agent never answers its own decisions.
The captain's words ask for it: the agent makes the smaller decisions itself and keeps them for review.
Approving the spec binds the agent's calls, and reopening one moves it into the next round.
The agent's calls are kept for review, and a person need not sign each one off.
The code and the shaper's agent file in `workspace-template/` still say the agent never answers a decision, and pieces 1, 3 and 4 change them.

### Ratings and the cut

![How ratings become the asked decisions](../diagrams/06-decision-triage.drawio.svg)

The shaper rates each decision from 1 to 5 on three scales:

- **Impact**: how much of the build depends on it.
- **Undo cost**: how expensive it is to change after the build starts.
- **Uncertainty**: how little the ticket and the code settle it.

The engine, never the prompt, computes `score = impact × (undo cost + uncertainty)`, which runs from 2 to 50.
It sorts by score, with ties broken by decision id.
Facts sit outside the cut: the shaper marks a decision `fact` only when a citation settles it, and a fact is never asked.
Every other decision carries options, tradeoffs, a recommendation and a one-line reason, so the engine can set it to `ask` or `agent`; an agent call's answer is its recommendation.
The engine places the must-ask decisions first (see [Must-ask rules](#must-ask-rules)), then fills the remaining places in score order with the decisions at or above the floor, up to N at most.
A decision that qualifies but does not fit under N spills into the next round.

N is contextual, as the captain asked: a ticket with three meaningful decisions asks three, and a large one asks up to 10.
The engine reads two settings.

| Setting | Default | Meaning |
| ------- | ------- | ------- |
| `ask_cap` | 10 | The most decisions asked in a round. It may be lowered in the workspace, and never above 10, the schema's ceiling on open decisions. |
| `ask_floor` | 12 | The lowest score worth a person's time. 12 is impact 3 with undo cost 2 and uncertainty 2. |

The floor is a starting value, not a measured one. Piece 3 sets it from the reopen counts that run records keep, and the proof piece checks it on real sessions.
When no must-ask decision exists and none reaches the floor, the round asks nothing and goes to approval of the spec with its agent and fact decisions.

### Must-ask rules

The engine asks these whatever their score and takes their places before the score order, and they spill into the next round when more than N qualify:

1. A decision that reverses an ADR or an intent entry.
2. A decision that touches credentials or security.
3. A decision the ticket itself asks.
4. The approaches decision of the superpowers template, which is always its first asked decision.

The shaper may rate a decision low and the engine still asks it, because the rules read the decision's marks (`reverses`, `touches`, `ticket_asks` and `approaches`) and not its rating.
The engine places a decision marked `approaches` first among the must-ask decisions.
The engine refuses an `agent` decision that carries any of the four marks.
The marks are the shaper's own report, so an unmarked call can slip through; the Risks section names it.

A must-ask decision is never bound by approval with the agent's pick standing:

- **A person at the gate.** An unanswered must-ask decision stays open for that person. The spec gate does not accept approval while one is open, and the decision is asked again, past the round cap if need be, since the cap bounds the shaper's re-ranking and not the person's answers.
- **Auto mode.** A run may be started in auto mode, chosen at Start beside the template (piece 4), with no person at the spec gate. The agent then reviews the spec and may accept it, must-ask decisions included, once the spec's confidence reaches the threshold. If it has not reached it after the turn limit, the run stops at the gate and asks a person, the human in the loop.

### Auto mode

Auto mode has two settings, whose values a build piece sets as it does `ask_floor`, from reopen counts and real sessions.

| Setting | Default | Meaning |
| ------- | ------- | ------- |
| `auto_threshold` | 0.8 | The least spec confidence at which the agent may accept the spec itself. |
| `auto_turns` | 3 | The review turns the agent gets to reach the threshold before it asks a person. |

The confidence is derived, never the model's own word, as [evidence-scoring.md](evidence-scoring.md) derives a plan's confidence from verdicts and their evidence.
Each decision counts by its score, so the calls that matter weigh most, and it counts 1 when evidence settles it and 0 when it does not:

- a `fact` with a citation counts 1;
- an `ask` decision a person answered counts 1, and one the agent answered in auto mode counts 1 only when its reason cites evidence, as an agent call does;
- an `agent` call counts 1 when its reason cites evidence, and 0 when it gives only an opinion;
- an open or reopened decision with no answer counts 0. An `ask` decision the agent answered in auto mode counts by its evidence as above, whether it is `open` or `held`.

In auto mode no person answers, so the agent's review answers each `ask` decision with its recommendation and reason, recorded as the agent's answer (`answered_by: "agent"` in `answers.vN.json`). The must-ask decisions stay open until the spec is accepted, and close together with its acceptance once the confidence is at or above `auto_threshold`.

The confidence is the weighted share. A small pure module computes it, with a table of examples, so changing the weights is a reviewed edit with tests.
Each turn the agent reviews the spec, folds in what it finds, and the engine recomputes the confidence.
The engine records the confidence and the turns used in `run.json`.

## The spec.json contract

One file, `spec.json`, is the contract between the session and the pipeline.
The engine owns it: it validates the shaper's output against a JSON Schema in this repo, writes each version, and renders `spec.md` from it, so the two never drift.
`implement` reads `spec.json`, and its `factory` block names the domains, profile and needs that `spec.md` carries today.

```json
{
  "version": 2,
  "parent": 1,
  "template": "decision-cards",
  "destination": "pipeline",
  "summary": "Add a retry budget to the hook dispatcher.",
  "figures": [
    {
      "id": "flow",
      "title": "Dispatch retry flow",
      "source": "figure-flow.drawio",
      "image": "figure-flow.drawio.svg",
      "changed": false
    }
  ],
  "decisions": [
    {
      "id": "d1",
      "title": "Where the retry budget is counted",
      "tier": "ask",
      "status": "open",
      "ratings": { "impact": 5, "undo_cost": 4, "uncertainty": 4 },
      "score": 40,
      "rank": 1,
      "options": [
        { "id": "per-run", "label": "Per run", "tradeoffs": "Simple; one noisy hook uses it all." },
        { "id": "per-hook", "label": "Per hook", "tradeoffs": "Fair; one more setting." }
      ],
      "recommended": "per-hook",
      "reason": "A shared budget lets one noisy hook starve the rest."
    },
    {
      "id": "d2",
      "title": "Log format of a retry",
      "tier": "agent",
      "status": "closed",
      "ratings": { "impact": 1, "undo_cost": 1, "uncertainty": 2 },
      "score": 3,
      "rank": 2,
      "options": [
        { "id": "one-line", "label": "One line per retry", "tradeoffs": "Greppable; no batching." },
        { "id": "summary", "label": "One summary per run", "tradeoffs": "Short; hides which retry failed." }
      ],
      "recommended": "one-line",
      "answer": "one-line",
      "reason": "Matches the existing dispatcher log lines."
    },
    {
      "id": "d3",
      "title": "Language of the dispatcher",
      "tier": "fact",
      "status": "closed",
      "ratings": { "impact": 2, "undo_cost": 3, "uncertainty": 1 },
      "score": 8,
      "answer": "Python",
      "citation": "python/ticket_agent/workflows.py:17"
    }
  ],
  "requirements": ["A hook that fails 3 times is parked, not retried."],
  "scope": ["python/ticket_agent/"],
  "factory": { "domains": ["ticket-agent"], "profile": "backend", "needs": [], "validation": "Unit tests of the dispatcher." },
  "counts": { "asked": 1, "agent": 1, "fact": 1, "reopened": 0 }
}
```

The example is illustrative, with an invented ticket. The contract is the schema in `python/agent_runner/spec.py`, built in piece 1.
A mark (`reverses`, `touches`, `ticket_asks`, `approaches`) is a boolean on the decision, `reopens` counts how often a person reopened it, `answered_by` names who closed an `ask` decision, and the `factory` block needs a `validation` strategy as `spec.md` does today.
Piece 1 builds the schema, the cut, `spec.md` rendering and the gate's reading of `spec.json`; the shaper writes the ratings and the engine stores `spec.json` from piece 3.
Its rules, which the engine's check enforces:

- `tier` is one of `ask`, `agent` and `fact`. Every decision that is not a fact needs options, a recommendation and a `reason`, and a `fact` needs a `citation`.
- A decision may carry the marks `reverses`, `touches`, `ticket_asks` and `approaches`, which the must-ask rules read.
- A decision has ratings from 1 to 5, and the engine writes `score` and `rank` itself, and enforces the cap and the cut. The shaper's ratings and marks still decide what qualifies to be asked.
- At most `ask_cap` decisions are `ask` and open, and never more than 10. A decision that qualifies but waits for a later round has the status `held`, which the cap does not count, and the engine turns it to `open` when it takes a place in a round. A `held` decision is not closed, so approval is refused while a must-ask decision is `held` or `open`.
- An `ask` decision that is closed has an answer recorded in `answers.vN.json`, from a person, or from the agent's review in auto mode with `answered_by: "agent"`.
- A must-ask decision is closed only by a person's answer, or by the agent in auto mode with the confidence at or above `auto_threshold`. The engine refuses any other close.
- `template` is `decision-cards` or `superpowers`, and `destination` is `pipeline` or `spec-only` (see [Spec-only runs](#spec-only-runs)).
- Each figure names its pair, `source` and `image`, the artifact names `figure-<id>.drawio` and `figure-<id>.drawio.svg` kept with the run's artifacts. `changed` is true when the source differs from the parent version's.
- `scope` lists the areas the spec covers, and it holds no task breakdown, because `implement` plans from the spec.
- `counts` is written by the engine, and `run.json` records the same asked, agent, fact and reopened counts. A high reopen rate shows the ranking is wrong.

`decisions.json` stays as the per-round view the web app reads.
It gains the same `tier`, `ratings`, `rank`, `reason` and `citation` fields, and piece 1 settles whether the two files merge.

### Versions

![The versions of a spec](../diagrams/09-spec-versions.drawio.svg)

Every round writes a new version, `spec.v1.json`, `spec.v2.json` and so on, and none is overwritten or deleted, as the artifact store already keeps every version (see [artifacts.md](sdlc/artifacts.md#rules)).
A person never loses context unexpectedly and is never afraid to remove a decision, because the earlier version is one click away.

- `parent` names the version a new one grew from.
- The engine computes the difference between two versions: decisions added, removed, changed in tier or answer, and reopened. The compare view shows it.
- Approval pins one version. The run record names the pinned version, so it is clear where and when the spec was finalized.
- A reopened decision after approval is a new run or a new spec-only run, not an edit of the pinned version.

## Spec templates

![Two templates, one contract](../diagrams/07-spec-templates.drawio.svg)

The person picks the template at Start, beside the pipeline.
A pipeline file names its default with `spec_template`, and decision cards is the default, because it grows what the shaped pipeline does now.
A run keeps its template.
Both templates write the same `spec.json`, so the later steps never branch on the template.

### Decision cards

The template follows Infinitary's card pattern, which the captain likes:

- Answer first: the spec's summary leads, then the decisions.
- A figure for each part that has a flow, a state or a layout.
- A tradeoff table for each asked decision, on named qualities where high is better, with a few words in each cell.
- A tag on the recommended option and on the option that is as built.
- A write-in on every asked decision.
- Reasons folded away, opened on demand.

The asked decisions come first as cards, and the full list sits behind them.

### Superpowers spec

The template is the superpowers brainstorming skill's spec, adapted into the workspace template with its MIT licence and attribution kept, as `grill-with-docs` and `to-spec` were.
It covers the spec only: intent, goals, non-goals, anti-goals, constraints, the approaches considered, and the chosen design.
Nobody pairs on the plan breakdown, and `implement` plans from the approved spec.

The skill's builder check, which sorts what the builder may decide, maps onto the tiers:

| Builder check | Tier |
| ------------- | ---- |
| Answered already, in the ticket or the code | `fact` |
| Minor, the builder's own call | `agent` |
| Theirs, the person's call | `ask` |

The approaches are the first asked decision, and a must-ask case.
Its sections map into `spec.json`: the intent into `summary`, the goals, non-goals, anti-goals and constraints into `requirements`, and the approaches and design into `decisions` and `figures`.

## Diagrams

![How a figure is made, shown and changed](../diagrams/08-diagram-pipeline.drawio.svg)

Every figure in a spec is a `.drawio` and `.drawio.svg` pair, as in [docs/diagrams/](../diagrams/README.md), made with one tool.

- The shaper stays read-only, so it writes only the figure's draw.io XML to `.factory/out/figure-<id>.drawio` and lists the figure under `figures` in `decisions.json`, as the `drawio` skill directs. The engine runs the headless draw.io this repo already runs (the image `rlespinasse/drawio-desktop-headless`, as [scripts/export-diagrams.sh](../../scripts/export-diagrams.sh) does) on that file and writes the `.drawio.svg`. As built, the engine takes draw.io XML only: a Mermaid source is not converted, though the headless image can do it.
- No other diagram tool is added: no Mermaid renderer, no hand-drawn SVG and no layout checker.
- The session shows the `.drawio.svg` as an image in a viewer where a person zooms and selects. The viewer opens a figure fitted to the window, switches to actual size on the next press, and pans by drag. It shows the picture and runs no script.
- In the session a person changes a figure only with words: they select it and write what should change. The note goes with the round's answers, and the shaper redraws the figure. Only the shaper changes a figure's source, the engine re-exports its image, and a changed figure is marked in the next version.
- Outside the session, anyone may download the pair, edit it in draw.io and export it.
- `spec.json` names each pair, kept with the run's other artifacts and staged into the session's workspace as the `.factory/` files are. The sandboxed HTML frame stays only for runs already in flight.
- The artifact store refuses a version over 256 KiB, and four of the six SVGs on this page (05, 06, 08 and 10) are over it. As built, the engine exports each figure in up to three steps (the plain export, then `--optimize-svg`, then `--optimize-svg` without embedded fonts), keeps the first that fits the limit, and refuses the figure by name when none does, so the shaper draws fewer shapes. With the real export, diagram 05 is 355 KiB plain and 27 KiB optimised.

The `drawio` skill is in the workspace template. Piece 7 checked its source: draw.io's own skill in `jgraph/drawio-mcp` is AGPL-3.0, which a copied workspace must not inherit, so the template holds a skill written for it that points at that repository for the shapes it does not cover. `scripts/check-workspace-template.sh` checks that the skill's example is a figure source the engine accepts.

The engine's exporter is chosen with `SFCT_DRAWIO_EXPORT`: `docker` runs the headless image, a path runs that program as `<program> <source> <image> <flags>`, and `fake` draws a plain stand-in that the mock stack uses because the runner image has no Docker. Empty exports nothing, and the shaper is not asked for figures. The runner image has no Docker, so a live stack needs a program that reaches the headless image.

Two facts found while writing this page matter to piece 7:

- Conversion of a Mermaid file to a `.drawio` file works in the headless image (`-x -f xml` on a `.mmd` file wrote a `.drawio` file).
- `scripts/export-diagrams.sh` ran the image with `-u "$(id -u):$(id -g)"`. On a rootless Docker the mounted folder is not writable under that user, and every export failed with `Error writing to file`. The script now runs it as container uid 0 there, which rootless Docker maps to the host user, so the engine-side export can do the same.

The six figures on this page were authored as draw.io XML in the repo's dark palette and exported with the same command as the script, without `-u`.

## Spec-only runs

The captain's answer to where a session runs is: in a run, and as a spec-only run that a later run starts from.

A spec-only run uses the `spec-only` pipeline (`workspace-template/pipelines/spec-only.yaml`), which names `destination: spec-only`.
It reads the ticket, shapes it, takes the person's answers and ends at the approved spec.
It writes no code and opens no merge request, and a pipeline with `destination: spec-only` is runnable only while it holds no steps past the approval.
The shaping session writes `destination: "spec-only"` into `spec.json`.

Where it is saved, which piece 9 settled, is two places:

- The run keeps the pinned version in its artifacts, and `run.json` records it as `spec_saved` with the `spec.md` version.
  This is the source a later run reads, because the tracker ports have no operation that reads a ticket's comments or attachments.
- A comment on the ticket carries the approved spec and the id of the run that keeps it, written through the tracker's existing comment operation under a marker, so a retry updates it and does not add a second one.
  It is for the people who read the ticket.
  The ticket goes back to `ready`, because nothing was built.

A later run on the ticket starts from the newest completed spec-only run that saved a spec.
The service finds it when the run starts and gives it to the workflow as `spec_from`.
The workflow then skips `shape` and the plan, copies the spec (`spec.md`, `spec.json`, `decisions.json` and the figure pairs) into its own run with `destination` set to `pipeline`, and reads it as the approved spec, so `implement` plans from it.
The copy is never shared, so the later run's record holds what it built from, and its `run.json` records `spec_from`.
A run that cannot read the saved spec fails and does not shape again.
A reopened decision is a new spec-only run, as the [Versions](#versions) section says.

## Decisions

The captain's answers come first, then the decisions made for the plan.
Reply to the pull request with a number to reopen one.

### The captain's answers

| # | Decision | Reason |
| - | -------- | ------ |
| A1 | A session runs in a run, and as a spec-only run that a later run starts from. | Their words pass the spec into a pipeline, which a saved spec does. It gives up some speed, since piece 9 adds a pipeline. |
| A2 | The number asked is contextual, up to 10: a ticket with three meaningful decisions asks three. | Their words: contextual, up to 10. It replaces the recommended fixed 5, and the engine uses a floor and a cap (see [Ratings and the cut](#ratings-and-the-cut)). |
| A3 | Specs have versions, so a person can compare how a spec evolved and know where and when to finalize it. | Their words: so context is not lost unexpectedly, and nothing is feared lost or removed. See [Versions](#versions). |
| A4 | Every figure is a `.drawio` and `.drawio.svg` pair, made with the `drawio` skill and the headless draw.io the repo already runs. No other diagram tool. | Their words: do not introduce and maintain a bunch of tools. |
| A5 | In the session a person drives a diagram with words and zooms and selects it. Anyone may download the pair to edit and export it. | Their words: an interactive draw.io window is hard to maintain. |
| A6 | The superpowers template covers the spec only. | Their words: nobody pairs on the plan breakdown, and the focus is the interactive spec. |
| A7 | This page gets a careful review. | Their choice on the plan: it reverses a glossary rule and sets the contract eight pieces build on. |
| A8 | In auto mode the agent may review and accept the spec once its confidence is acceptable, and after a set number of turns without it, asks a person. | The captain's answer on the review. See [Auto mode](#auto-mode). With a person at the gate, an unanswered must-ask decision stays open for that person, which is the design's reading of the human in the loop. |
| A9 | The spec's diagrams live alongside the run's other artifacts, and how they are grouped and whether tasks share them in the shared AI workspace is decided later. | The captain's answer on the review. The engine runs the export, so the shaper stays read-only. See [Diagrams](#diagrams) and the open question. |

### Decisions made for the plan

| # | Decision | Reason |
| - | -------- | ------ |
| 1 | The must-ask rules in [Must-ask rules](#must-ask-rules). | The agent should not settle a call that reverses a written decision, touches security, or answers the ticket's own question. |
| 2 | One contract, `spec.json`, with a JSON Schema in the engine. The engine renders `spec.md` and writes the file. | The two never drift, and the engine already owns the artifact store. |
| 3 | The engine sorts and cuts. The shaper only rates. | The limit holds in code, not in a prompt. |
| 4 | Three tiers. An agent call needs a reason and a fact needs a citation. | A call nobody can audit is not worth keeping. |
| 5 | Approving the spec binds the agent's calls, and reopening one moves it into the next round. | The calls are kept for review, not for sign-off. |
| 6 | `run.json` records asked, agent, fact and reopened counts. | A high reopen rate shows the ranking is wrong. |
| 7 | The template is chosen at Start, a pipeline file names a default with `spec_template`, and a run keeps its template. | One choice, made where the pipeline is made. |
| 8 | Decision cards is the default template. | It grows what the shaped pipeline does now. |
| 9 | The superpowers builder check maps onto the tiers, and its plan breakdown is left to `implement`. | The mapping keeps the formal spec's sorting without a second contract. |
| 10 | Only the superpowers brainstorming skill is adapted, keeping its MIT licence and attribution. | The writing-plans skill is outside the interactive spec. |
| 11 | Decision cards use Infinitary's card pattern (see [Decision cards](#decision-cards)). | The captain likes it. |
| 12 | Piece 2, files instead of inline replies (#151), comes before triage. | Longer lists and figures make the inline reply fail more often, and 3 of 5 lab Shape sessions already failed it. |
| 13 | The round cap stays at 3, and the shaper re-ranks after each round. | The cap bounds cost, and re-ranking follows the answers. |
| 14 | The schema keeps its ceiling of 10 open decisions as the upper bound of N. | It is already enforced. |
| 15 | The epic is `theme: factory`, and pieces 5, 6 and 7 carry `theme: ui`. | They change the web app. |
| 16 | Runs already in flight keep the old shape path behind `workflow.patched`. | A deploy must not break a run mid-shape. |
| 17 | Switching template in the middle of a run is left out. | It needs a way to map answers between templates. |
| 18 | The viewer opens every figure fitted, then at actual size, and pans by drag. A note on a selected figure goes with the round's answers. | It is the way Infinitary shows a figure. |
| 19 | The `drawio` skill goes into the workspace template after piece 7 checks its source and licence. | The skill is the one diagram tool. |
| 20 | `spec.json` names each figure's pair. Only the shaper changes the source and only the engine writes the image. | One writer per artifact, and the shaper stays read-only. |

## Lessons from the kit debriefs

The prompt-pack and factory-kit debriefs in PR #180 teach four things this design takes, and one it avoids.

- **Interview only for what the code cannot answer.** The prompt-pack's interview asks the person only what the investigation could not settle. The `fact` tier is that rule, with a citation as the proof.
- **Re-read the evidence.** The debriefs adopt an evidence re-check rule (issue #67). Facts carry citations so a check can re-read them, and piece 1's check refuses a fact with none.
- **Right-size the work.** A kit that carries its own runtime clashes with the rule that Temporal owns durable runs, and its recommendation is to take the checklists and not the runtime. This design takes one superpowers skill, not the plugin, and its stories are small enough to review one at a time.
- **Test with a cold reader.** The prompt-pack rereads its prompts as a new session. The proof piece has the `implement` step read `spec.json` with no other context.
- **Do not copy what has no licence.** The prompt-pack has no licence file, so nothing from it is copied here.

## Build stories

Piece 0 is this page and the epic issue.
Each story below is filed once this page is approved, with its acceptance naming a command.
The `verify-sfct-*` commands are run through `.claude/skills/verify-sfct-shared/scripts/run.sh <domain>`.

![The pieces and their order](../diagrams/10-speccing-pieces.drawio.svg)

| Piece | Story | Acceptance |
| ----- | ----- | ---------- |
| 1 | **Spec contract** (`theme: factory`): the schema for `spec.json`, the tier, rating, rank, reason and citation fields, versions with `parent`, the engine's floor-and-cap cut, `spec.md` rendered from it, and `implement` reading it. | `cd python && uv run --frozen pytest -q tests/runner/test_artifacts.py` refuses an ask or agent decision with no options, recommendation or reason, a fact with no citation and an agent call that carries a must-ask mark, and the cut asks exactly the decisions above the floor, at most 10. `run.sh workflow` passes. |
| 2 | **Shape and Investigate write files** (`theme: factory`), adopting #151. | A canned reply with text before the first marker no longer fails, and a repair turn names only the bad file. `run.sh workflow` passes. |
| 3 | **Decision triage and auto mode** (`theme: factory`): ratings, must-ask marks, re-ranking each round, counts in `run.json`, and auto mode with its confidence, threshold, turn limit and hand-off to a person. | On the fake harness a 24-decision round asks only the decisions above the floor and lists the rest, and a decision that reverses an ADR is always asked. With a person at the gate an unanswered must-ask decision refuses approval. In auto mode a run at or above `auto_threshold` accepts the spec, and one below it stops at the gate after `auto_turns` and waits for a person. `run.sh workflow` passes. |
| 4 | **Two spec templates and the choice at Start** (`theme: factory`): `workspace-template/spec-templates/`, the adapted skill, `spec_template` in pipelines, a template select and an auto mode choice on the Start page. | `run.sh workspace` passes, and `run.sh web` starts the mock stack's HOOK-102 with each template and once in auto mode. |
| 5 | **Decision cards view with the full list** (`theme: ui`), with the version compare. | `run.sh web` shows the asked cards with tradeoff tables and the list filtered by tier, and Reopen moves a decision into the next round, which the run API shows. The compare view shows two versions' difference. |
| 6 | **Superpowers spec view** (`theme: ui`). | `run.sh web` shows the spec sections and the person's calls for a superpowers run, and no plan. |
| 7 | **draw.io diagrams in a spec** (`theme: ui`): the skill in the workspace template, the engine-side export, a figure size rule against the store's 256 KiB limit, the viewer, and a note on a selected figure. | `run.sh workspace` passes with the skill, `scripts/export-diagrams.sh --check` is clean, `run.sh web` opens a figure fitted then at actual size, a note on a selected figure comes back as a redrawn pair, and the pair downloads and opens in draw.io. |
| 8 | **Prove the session on both templates** (`theme: factory`). | `run.sh workflow` and `run.sh web both` pass for each template on the fake harness, and one real Sonnet 5.5 medium shape session per template on the mock stack keeps its `run.json` counts. |
| 9 | **Spec-only runs** (`theme: factory`). | A spec-only run ends at the approved spec and saves it on the ticket, and `run.sh workflow` shows a later run from that ticket skip `shape`. |

Pieces 1 and 2 merge before 3, and piece 4's auto mode choice merges after piece 3, which builds auto mode. A piece that changes a shared file, `python/agent_runner/artifacts.py` or `web/src/features/run/DecisionsPanel.tsx`, says so in its issue.

## Risks

- The shaper leaves the mark off a security or ADR call, so the engine lets the agent decide it. Reopened agent calls in `run.json` show it, and the proof piece reads them.
- The model rates badly and decides a big call quietly. The must-ask rules, the full list and the reopen counts in `run.json` show it early, and the proof piece reads them on real sessions.
- The confidence score can be wrong: it counts evidence, not truth, so a spec may clear the threshold and still hold a bad must-ask call. The threshold and turn limit are settings, auto mode is a choice made at Start, and `run.json` records the confidence for review.
- The floor is a guess. It is a setting, and piece 3 tunes it from reopen counts.
- Longer replies cost more per round, which #149 already tracks.
- The headless draw.io image is large and slow to start, and the repo's exports run 0.6 to 1.3 MB each as SVG. Piece 7 measures a session's cost before it commits.
- The superpowers template depends on a skill from a plugin that may change. The adapted copy is pinned to a version and attributed.

## Open questions

- Can a run switch template mid-session? The design page owner decides after the proof piece.
- Does `decisions.json` merge into `spec.json`? Piece 1 decides.
- How are a run's figures grouped in the shared AI workspace, and may tasks share them? The captain will decide.
- How does a live stack, whose runner image has no Docker, reach the headless draw.io? Piece 7 built the exporter as a setting and left the stack's wiring open.

## References

- [sdlc/shape.md](sdlc/shape.md) and [sdlc/artifacts.md](sdlc/artifacts.md): the phase and the artifacts.
- [archive/stage-1-shaping-design.md](../archive/stage-1-shaping-design.md): the shaping design that is built.
- [direction.md](direction.md): the epics.
- [../guides/epic-delivery.md](../guides/epic-delivery.md): how an epic is delivered.
- [../diagrams/README.md](../diagrams/README.md): the diagram pairs.
