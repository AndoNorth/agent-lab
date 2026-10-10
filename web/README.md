# Ticket agent web app

Install with `npm install`, then start the dev server with `npm run dev` (http://localhost:5173).
The dev server proxies `/webhook` to n8n at http://localhost, so the n8n stack must be running.
Run the tests with `npm test`, lint with `npm run lint` and build with `npm run build`.
The app calls `GET /webhook/tickets` to list tickets.
It calls `POST /webhook/runs` to start a run.
The run list screen comes later, so today a run is reached from the Start page or by its URL.
It calls `GET /webhook/run?id=<run_id>` to poll one run until it reaches a terminal state.
