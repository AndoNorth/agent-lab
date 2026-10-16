# Ticket-to-MR agent UI: theme and layout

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
- Narrow screens (under 720px): action panel moves to the top, timeline collapses to an accordion ("3 of 7, current: Approve plan"), Pause and Cancel stay in a sticky bar.
- Reject with feedback and Request changes open a Dialog, so feedback text never crowds the panel.
- Dev drawer: a right-hand Sheet, 340px wide, over any screen.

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
  --pri: #0f9d62;
  --prifg: #ffffff;
  --ring: #0f9d62;
  --nav: #ffffff;

  --s-run: #0b79b0;
  --s-wait: #b26a00;
  --s-pause: #5d6b82;
  --s-retry: #c2570a;
  --s-budget: #7b3fc4;
  --s-fail: #d1213a;
  --s-cancel: #5d6b82;
  --s-done: #0f8a55;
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

| Badge label | Token | Applies to | Icon key |
|---|---|---|---|
| Running | `--s-run` | `RUNNING` with no active retry | `run` |
| Waiting for approval | `--s-wait` | `AWAITING_PLAN_APPROVAL`, `AWAITING_MR_REVIEW` | `wait` |
| Waiting for your answer | `--s-wait` | `AWAITING_ANSWER` | `wait` |
| Paused | `--s-pause` | `PAUSED` (user or rate limit) | `pause` |
| Retrying | `--s-retry` | `RUNNING` and `retry` is not null | `retry` |
| Budget exceeded | `--s-budget` | `BUDGET_EXCEEDED` | `budget` |
| Failed | `--s-fail` | `FAILED` | `fail` |
| Cancelled | `--s-cancel` | `CANCELLED` | `cancel` |
| Completed | `--s-done` | `COMPLETED` | `done` |
| Offline | `--s-cancel` | `UNKNOWN` (worker offline) | `offline` |

The icon keys are placeholders.
The mockup drew them by hand in a lucide style.
Pick the final lucide icons at build time, and finalise the hex values then if contrast needs it.

## Layout

All widths are for desktop at 1280px.

### Start screen

- Two columns.
- Left: ticket list grouped by HOOK, BILL, AUTH, BUG. Each row shows key, summary, type, priority and size. A search box filters by text, type and priority. The selected row is highlighted.
- Right: a sticky budget panel with the preset chooser (25k, 50k, 100k), the total cap with its Plan and Implement split, "runs this hour: n of cap", and the primary Start run button.
- The mockup shows free "Max tokens" and "Max cost" inputs. These are replaced by the preset chooser (see the user story file), and there is no cost cap.

### Run detail

- Header: ticket key and summary, the state badge, and Pause and Cancel.
- Left rail (240px): the steps timeline, one row per execution with duration, retries and spend.
- Main column, top to bottom: the state-dependent action panel, the meters (tokens used of the cap, cost, runs this hour), then tabs (Retry log, Events, Plan).
- The action panel is the first thing in the main column, so the thing waiting on the user is never below the fold.
- Banners above the content: "LLM limit reached" while a shared limit is active, and "Worker offline, runs are safe" when the view is degraded.

### Run list

- One row per run: id, ticket, status badge, step reached (for example 3/7), spend, start time.
- The whole row links to run detail.
- A segmented filter by state sits at top right.

### Dev drawer

- Sheet, 340px, slides in from the right and leaves the page visible behind it.
- Failure toggles (LLM 429, LLM timeout, GitLab 500, JIRA 503), each with a mode: next N calls or until cleared.
- Per-target latency sliders with a restore-defaults button, and an LLM tokens-per-minute setting.
- Reset mock data (asks for confirmation when runs are active).
- Links: Temporal UI, and the n8n execution for the current run.

## Not decided here

- Final icon set and any hex adjustments for contrast.
- Empty, loading and error states for each screen.
- Motion and transitions.
