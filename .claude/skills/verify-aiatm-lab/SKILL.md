---
name: verify-aiatm-lab
description: Smoke test a running lab UI (the Start page against the lab's real tracker) in a real browser, read-only - the ticket list loads, the Group and Sprint selectors change it, Refresh re-reads it, no console errors. Use after rolling a change out to a lab, or when someone asks whether the lab UI works. Never starts a run. Needs verify-aiatm-shared.
---

# verify-aiatm-lab

The other domains prove a change on an isolated mock stack on this machine.
This one proves a lab that is already running, which is usually on another machine and reachable only through an ssh tunnel.
Read [verify-aiatm-shared](../verify-aiatm-shared/SKILL.md) first.

## When to use

- You rolled a change out to a lab and want to see the Start page work against its real tracker.
- You are about to demo a lab and want to know the list loads.

It reads and clicks Refresh.
It never starts a run, answers a gate or writes to the tracker, so it is safe against a lab on a real JIRA backend.

## Run

```bash
S=.claude/skills/verify-aiatm-shared/scripts
ssh -f -N -L 21517:127.0.0.1:21517 <user>@<lab-host>     # the lab's web app, once
export AIATM_VERIFY_WEB_URL=http://127.0.0.1:21517
export AIATM_VERIFY_CDP_URL=<devtools url>                  # optional, see below
$S/doctor.sh --no-stack --web
$S/run.sh lab axi
```

A cold list takes up to a minute on a real tracker, because it runs one search per team.
Open the page once before a demo so the service has it cached.

## Which browser

- Without `AIATM_VERIFY_CDP_URL` the driver launches a private Chromium, so the lab web app must be reachable from this machine.
- With it the driver attaches to a browser that is already running with remote debugging on, such as a real Windows browser from WSL.
  `eval "$(browser-cdp ensure)"` is one way to start one and prints `CHROME_DEVTOOLS_AXI_BROWSER_URL`, which is the value to use.
  Any Chromium browser started with `--remote-debugging-port` works.

## What it checks

See [features/start-page-views.md](features/start-page-views.md).
Evidence lands in `.verify-evidence/lab/<run>/axi/`, with a screenshot per step.
