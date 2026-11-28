---
status: implemented
date: 2026-10-10
updated: 2026-11-28
issues: []
scope: [web]
---

# Factory UI: theme and layout

Frame of reference for building the SPA in `web/`.
It records the decisions locked in the design session and the exact token values from the approved mockup (theme B).
Where this file differs from the spec (`docs/superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md`), the spec wins.
The source mockup is `.lavish/ui-theme-layout.html` in the main checkout (untracked scratch).

## Decisions

- Stack: React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query.
- Theme: B, "ops console".
  Dark, monospace, 4px radius, uppercase tracked labels, green primary, high-contrast status colours.
- Colour mode: follows the system by default, with a light, dark and system toggle in the top nav.
  The light variant has its own tuned status colours.
- Density: comfortable (shadcn default spacing).
- Run detail layout: timeline rail on the left (fixed 240px), action panel at the top of the main column, then meters, then tabs for the retry log and details.
- Narrow screens (under 720px): action panel moves to the top, timeline collapses to an accordion ("Step 3 of 7: Approve plan"), Pause and Cancel stay in a sticky bar.
- Reject with feedback and Request changes open a Dialog, so feedback text never crowds the panel.
- Dev drawer: a right-hand Sheet, 340px wide, on a wide screen and full screen below 720px.

## Design tokens

Dark is the default.
Add `class="light"` to the root for the light variant.

```css
:root {
  --bg: #0b0e14;       /* page background */
  --card: #10141c;     /* cards, panels */
  --fg: #d6deeb;       /* text */
  --mut: #7d8aa0;      /* muted text */
  --bd: #222a38;       /* borders */
  --mutbg: #171d28;    /* muted surfaces, track of progress bars */
  --pri: #3ddc97;      /* primary action, active tab */
  --prifg: #04130c;    /* text on primary */
  --ring: #3ddc97;     /* focus ring */
  --r: 4px;            /* radius */
  --rb: 3px;           /* badge radius */
  --nav: #0d1118;      /* top nav background */

  --s-run: #4cc9f0;
  --s-wait: #ffb703;
  --s-pause: #8b95a7;
  --s-retry: #fb8500;
  --s-budget: #c77dff;
  --s-fail: #ff5d73;
  --s-cancel: #8b95a7;
  --s-done: #3ddc97;
  --warnbar: #ffb703;  /* budget threshold marker */
}

.light {
  --bg: #f4f6f9;
  --card: #ffffff;
  --fg: #162033;
  --mut: #5d6b82;
  --bd: #d9dfe9;
  --mutbg: #eaeef4;
  --pri: #0c7a4b;
  --prifg: #ffffff;
  --ring: #0c7a4b;
  --nav: #ffffff;

  --s-run: #09628e;
  --s-wait: #875000;
  --s-pause: #525f73;
  --s-retry: #994508;
  --s-budget: #783cc2;
  --s-fail: #b41c32;
  --s-cancel: #525f73;
  --s-done: #0c6a41;
  --warnbar: #b26a00;
}
```

Suggested mapping to shadcn variable names:

| shadcn | token |
|---|---|
| `--background` | `--bg` |
| `--card` | `--card` |
| `--foreground` | `--fg` |
| `--muted` | `--mutbg` |
| `--muted-foreground` | `--mut` |
| `--border`, `--input` | `--bd` |
| `--primary` | `--pri` |
| `--primary-foreground` | `--prifg` |
| `--ring` | `--ring` |
| `--radius` | `--r` |

## Typography

- One monospace stack for everything: `ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace`.
- Base size 13px, line height 1.45.
- Headings (`h4` in the mockup): 15px.
- Labels, column headers, tab labels: 11px, uppercase, letter spacing 0.05em.
- Badges: 10.5px, weight 700, uppercase, letter spacing 0.04em.
- Buttons: 11px, uppercase, letter spacing 0.04em, height 28px, radius `--r`.
- Numbers (tokens, cost, durations, ids) use tabular numerals so columns line up.

## Components

- Cards: 1px `--bd` border, `--card` background, no shadow, radius `--r`.
- Tabs: underline style. The active tab has a 2px `--pri` bottom border and `--pri` text.
- Current timeline step: 2px inset left bar in `--s-wait`, with a 9% `--s-wait` tint over `--card`, square corners.
- Progress bar (budget meter): 7px high, `--mutbg` track, `--pri` fill, and a 2px `--warnbar` marker at the phase allowance.
- Badges: 22px high, an icon plus an uppercase label, text and border in the state colour on a tinted background.
- Logo: `>_` in `--pri` before the product name in the top nav.

## Status badges

Hue and icon are fixed per state.
Colour is never the only signal: every badge has an icon and a label.
Ten badges: the eight from the mockup, `offline` (added by the spec for the wrapper-only `UNKNOWN` state) and `Waiting for your answer` for a question.

| Badge label | Token | Applies to | Lucide icon |
|---|---|---|---|
| Running | `--s-run` | `RUNNING` with no active retry | `Loader` (spins unless reduced motion is asked for) |
| Waiting for approval | `--s-wait` | `AWAITING_PLAN_APPROVAL`, `AWAITING_MR_REVIEW` | `Hourglass` |
| Waiting for your answer | `--s-wait` | `AWAITING_ANSWER` | `CircleQuestionMark` |
| Paused | `--s-pause` | `PAUSED` (user or rate limit) | `CirclePause` |
| Retrying | `--s-retry` | `RUNNING` and `retry` is not null | `RefreshCw` |
| Budget exceeded | `--s-budget` | `BUDGET_EXCEEDED` | `CircleDollarSign` |
| Failed | `--s-fail` | `FAILED` | `CircleX` |
| Cancelled | `--s-cancel` | `CANCELLED` | `Ban` |
| Completed | `--s-done` | `COMPLETED` | `CircleCheck` |
| Offline | `--s-cancel` | `UNKNOWN` (worker offline) | `WifiOff` |

The icons and the hex values above are final.
The light values were darkened until every badge colour reaches a WCAG contrast of 4.5 on its own tint over the page, card and muted backgrounds, and `web/src/lib/contrast.test.ts` fails when a token drifts.
The dark values were already above 4.5.
With no choice made in the header, the app follows the system colour mode and switches live when it changes.

## Layout

All widths are for desktop at 1280px.

### Start screen

- Two columns.
- Left: ticket list grouped by HOOK, BILL, AUTH, BUG. Each row shows key, summary, type, priority and size. A search box filters by text, type and priority. The selected row is highlighted.
- Right: a sticky budget panel with the preset chooser (100k, 200k, 400k), the total cap with its Plan and Implement split, "runs this hour: n of cap", and the primary Start run button.
- The mockup shows free "Max tokens" and "Max cost" inputs. These are replaced by the preset chooser (see the user story file), and there is no cost cap.

### Run detail

- Header: ticket key and summary, the state badge, and Pause and Cancel.
- Left rail (240px): the steps timeline, one row per execution with duration, retries and spend.
- Main column, top to bottom: the state-dependent action panel, the meters (tokens used of the cap, cost, runs this hour), then tabs (Retry log, Events, Plan).
- The action panel is the first thing in the main column, so the thing waiting on the user is never below the fold.
- Banners above the content: "LLM limit reached" while a shared limit is active, and "Worker offline, runs are safe" when the view is degraded.

### Run list

- One row per run: the ticket key and title, the status badge, the step it is at (`At Approve plan`), spend of the budget, start time. A run that never read its ticket reads `Ticket <number>`.
- The whole row links to run detail, and a run waiting at a gate is reopened at that gate.
- Filter chips by state with counts sit above the list: All, Needs you, Running, Paused, Completed, Failed, Cancelled, and Offline while the worker is down.
- The list holds the 50 most recent runs and every run that is still open.
- Below 720px a row is a block: ticket, then badge, then step, spend and time.

### Dev drawer

- Sheet, 340px, slides in from the right and leaves the page visible behind it. Below 720px it is full screen.
- Failure toggles (LLM 429, LLM timeout, GitLab 500, JIRA 503), each with a mode: next N calls or until cleared.
- Per-target latency sliders with a restore-defaults button, and an LLM tokens-per-minute setting.
- Reset mock data (asks for confirmation when runs are active).
- Links: Temporal UI, and the n8n execution for the current run.

## Not decided here

- Motion and transitions beyond the spinning Running icon.
