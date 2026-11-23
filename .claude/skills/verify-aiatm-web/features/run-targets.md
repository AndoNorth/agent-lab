# Run targets on the Start page

## Sub-features

- The Repo select lists the targets of `GET /webhook/targets`, the default chosen, and a read only target is labelled "(read only)".
- The Working directory select lists the target's directories, is disabled when there is only one, and goes back to the whole repo when the repo changes.
- Start is disabled for a read only repo, with the text "A run cannot change this repo yet."
- Start sends `target` and `workdir`, and a run on the writable mock target reaches the plan gate.
- The page has no horizontal scroll at 390px.

## How to get to it (user POV)

Open the Start page. With more than one target the Budget card starts with the Repo and Working directory selects.
With only the sandbox target neither shows and the start request has no target, as before.

## Driving it with Playwright

`verify.spec.ts`, the journey "Run targets: Start offers the repo and working directory, refuses a read only repo, and the run carries both".
It reads the targets from the API, compares the selects with them, catches the start request with `waitForRequest` and checks its body, then reads the run from the API.
It skips itself on a stack with only the sandbox target and on the JIRA tracker.
The chrome-devtools-axi driver does not cover it yet.

## Gotchas

- Select by label: `Repo` and `Working directory`.
- The registry comes from `seeds/targets-mock.yaml`, so the mock stack must have been started after that file existed.
- The run is left at the plan gate and cancelled at the end, because an open run keeps its ticket busy.
