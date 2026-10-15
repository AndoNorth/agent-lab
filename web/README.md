# Ticket agent web app

The web app uses [Vite+](https://viteplus.dev) (`vp`, installed globally).
Install with `vp install`, then start the dev server with `vp dev` (http://localhost:5173).
The dev server proxies `/webhook` to n8n at http://localhost, so the n8n stack must be running.
Run the tests with `vp test run`, lint with `vp lint` and build with `npm run build` (`tsc -b && vp build`).
The `npm run` scripts for dev, test, lint and build still work and call `vp`.
`vp check` also reports formatting differences, because the existing sources predate `vp fmt`.
The app calls `GET /webhook/tickets` to list tickets.
It calls `POST /webhook/runs` to start a run.
The run list screen comes later, so today a run is reached from the Start page or by its URL.
It calls `GET /webhook/run?id=<run_id>` to poll one run until it reaches a terminal state.
