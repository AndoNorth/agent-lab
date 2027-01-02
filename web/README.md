# Ticket agent web app

The web app uses [Vite+](https://viteplus.dev) (`vp`, installed globally).
Install with `vp install`, then start the dev server with `vp dev` (http://localhost:5173).
The dev server proxies `/webhook` to n8n at http://localhost, so the n8n stack must be running.
Run the tests with `vp test run`, lint with `vp lint` and build with `npm run build` (`tsc -b && vp build`).
The `npm run` scripts for dev, test, lint and build still work and call `vp`.
`vp check` also reports formatting differences, because the existing sources predate `vp fmt`.
The app calls `GET /webhook/tickets` to list tickets.
It calls `POST /webhook/runs` to start a run.
The Start page (Home) lists each ticket once: a ticket with an open run shows its state and an Open run link instead of being offered for a new run, and the `Runs` link in the header carries the open count.
The Runs screen keeps the full history, and a run page has a Start > Runs > ticket breadcrumb.
The Board screen (`/board`) shows issues and runs in five columns, Ready, Running, Waiting on you, Review and Done; a card carries the actions of its state (Start, an approval peek, feedback, Answer, Pause, Resume, Cancel, Extend budget, Restart); the `Board` link in the header carries the count of runs waiting on you.
It calls `GET /webhook/run?id=<run_id>` to poll one run until it is Completed or Cancelled.
A Failed run waits for a restart or a cancel, so it keeps polling.
