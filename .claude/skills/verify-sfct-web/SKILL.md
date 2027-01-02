---
name: verify-sfct-web
description: Prove a change to the web app works by driving it in a real browser against the isolated mock stack - home and ticket list, Start, the plan gate, the merge request gate, the run page, the run list, the board and its flow strip, and the /resources page - with Playwright and with chrome-devtools-axi, keeping screenshots and the run's API state as evidence. Use after any change under web/, or to a webhook the web app reads. Needs verify-sfct-shared.
---

# verify-sfct-web

The web app is how a person starts a run and answers its two gates.
This skill drives the app the way a person does, in a real Chromium, and reads the same facts back from the product's API as a second view, so a click is never the only proof.
Read [verify-sfct-shared](../verify-sfct-shared/SKILL.md) first.

## When to use

- You changed anything under `web/`.
- You changed a webhook the web app reads (`runs`, `tickets`, `rate`, `metrics`, the gate actions).

## Run

```bash
S=.claude/skills/verify-sfct-shared/scripts
(cd web && npm ci)      # once
$S/setup.sh             # once: the pinned Playwright
$S/run.sh web both      # Playwright, then chrome-devtools-axi, about six minutes; includes the board journey
$S/run.sh web playwright
$S/run.sh web axi
$S/run.sh web both -- --codehost gitlab   # also the merge request row of the strip on the mock GitLab
$S/run.sh web both -- --tracker jira   # the read-only tracker journey, on the JIRA tracker with a fake acli
```

`prepare.sh` starts the copy and the web app (`launch.sh --web`), then runs the doctor with `--web`.
Both drivers run the same journey: they reset the mock tracker, cancel any open run of the copy (a failed run is open until it is restarted or cancelled), and start a fresh run on `HOOK-102` with a budget of 100k.
A second journey then fails a run on ticket 7 and restarts it, which adds about two minutes.
A third journey runs only when the copy's code host is GitLab (`--codehost gitlab`): it reaches the merge request gate, sets the mock GitLab pipeline's status, and reads the strip's merge request row after each Check now.
On `-- --tracker jira` both drivers run one read-only journey instead: only labelled tickets, a run to Completed, the Tracker and MR strip saying read-only, and the Comment step skipped.
The two drivers are independent: Playwright is scripted and fast, and chrome-devtools-axi is a separate real Chrome that shows what an agent sees when it drives the page by hand.

## What it covers

The home page and its ticket list, the repo and working directory selects of run targets, the Start button's states, the plan gate with reject and re-plan, the merge request gate, the finished run, the runs list and its filters, the board (a run moving through its five columns), its flow strip and the /resources page (compared with `GET /webhook/metrics`) and its card actions (the Start panel, the plan peek and approve, a stale card's 409, Cancel to Done), border colours (a colour class wins over the default border colour), a narrow window, a failed run that waits for Restart or Cancel, a run that investigates first (Playwright only), the read-only tracker journey, a ticket by someone outside the repo (shown with its reason, not pickable, its start refused), and a clean console.
The map is in [features/README.md](features/README.md).

## Evidence

`$SFCT_VERIFY_EVIDENCE_DIR/web/<run-id>/` holds:

- `screenshots/NN-<name>.png` from Playwright, and `axi/screenshots/` from chrome-devtools-axi, numbered in the order they were taken.
- `data/*.json` and `axi/data/`: the run as `GET /webhook/runs/<id>` reports it after each action, including `run-final.json`.
- `playwright-output/<test>/trace.zip` and the transcripts.

Open the screenshots and look at them: a number printed in a transcript does not show a clipped button or a wrong colour.
In a PR the proof is a few embedded screenshots, each captioned with the claim it shows, and the `CHECK` lines of the API state, see [reporting-evidence.md](../verify-sfct-shared/reporting-evidence.md).
Web and dispatch are the domains where screenshots are expected.

## When it fails

The failing step names what it expected and what the page held.
Look at the screenshot taken just before, the matching `data/*.json`, and `$SFCT_VERIFY_EVIDENCE_DIR/stack/web-<port>.log`.
Run `$S/doctor.sh --web` if the page does not load or the proxy does not reach n8n.
