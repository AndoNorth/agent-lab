# Home and Start

## Sub-features

- The title "Ticket-to-MR agent" and the MOCK profile pill.
- The ticket list: the count on the page equals what `GET /webhook/tickets` returns.
- The budget presets and the split of the budget across the steps.
- The Start button: disabled until a ticket and a budget are chosen, enabled after.
- Start run: opens the run page for the new run.

## How to get to it (user POV)

Open the web app at `$AIATM_VERIFY_WEB_URL` (`http://localhost:<base+7>`).
The Start page is the home page: pick a ticket card, pick a budget, press Start run.

## Driving it with Playwright and chrome-devtools-axi

Playwright: `verify.spec.ts`, steps "Home lists the tickets..." and "Start stays disabled...", then "Start run opens the run page".
chrome-devtools-axi: `drive.sh` opens the page, reads `textContent` of the ticket cards and compares the count with `GET /webhook/tickets`, then clicks `HOOK-102` and the 100k preset.

By hand:

```bash
source $S/env.sh
chrome-devtools-axi open "$AIATM_VERIFY_WEB_URL"
```

## Gotchas

- The app upper-cases many labels with CSS, so match on `textContent`, not `innerText`.
- The dev server proxies `/webhook` to the copy's n8n through `AIATM_N8N_PROXY`.
  Without it the page loads and the ticket list is empty, which `doctor.sh --web` reports as a failed proxy check.
- Both drivers reset the mock tracker, so a ticket you started by hand is back at its seed.
