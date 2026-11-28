# Run targets

Spec: `docs/system-design/targets.md`.
The mock profile reads `seeds/targets-mock.yaml` (set in `stacks/ticket-agent/mock.env`): `sandbox` (default), `mock-service` (writable, working directories `.`, `src`, `docs`, `tests`) and `mock-deploy` (read only).
All of them clone the one mock sandbox repo, which has `docs`, `migrations`, `src` and `tests`, so this proves the plumbing and not a real repo or mirror.

## Sub-features

- `GET /webhook/targets` lists the targets with ids, names, working directories and write flags, and nothing else (no project, no mirror).
- A run start refuses an unknown target, a working directory with `..`, an absolute one and a read only target, each with a 400.
- A run on `mock-service` with the whole repo reaches the plan gate, and after approval the MR gate with the branch pushed and the three files of the canned patch.
- A canned patch that touches files outside the working directory cannot apply, so a `src` run fails at implement.
  That is the sparse workspace working.
- A working directory that does not exist fails the run before any edit.

## Driving it

`verify.sh` runs `scripts/check-targets.sh` after the ticket-agent check, on the stack's backends.
By hand: `source $S/env.sh; scripts/check-targets.sh`.
It ends `all checks passed`, or names each failed check and exits 1.

## Gotchas

- The registry is read when the wrapper and the runner start, so a change to `seeds/targets-mock.yaml` needs the stack recreated.
- A failed run keeps its ticket busy until it is restarted or cancelled, so the check cancels each failed run before it starts the next.
- No real Claude runs: the `fake` harness applies the canned patch.
  The stream-json trace and the mirror clone are covered by unit tests, and only a lab run proves them.
