# The file tracker and local code host

## Sub-features

- A ticket added to the tracker file by hand shows on the Start page's ticket list (`GET /webhook/tickets`).
- A run through both gates ends COMPLETED.
- The status is changed in the file, and a comment is added to it.
- The MR record names a branch that holds the commit, and the base branch is untouched.
- The file is put back as it was found, so a second run gives the same answer.

## How to get to it (user POV)

The no-account demo: `AIATM_TRACKER_BACKEND=file AIATM_CODEHOST_BACKEND=local ./scripts/stack.sh mock up`, then `./scripts/check-local-backends.sh`.
Here `run.sh workflow` does the switch and the check.

## Driving it with the script driver

`verify.sh` calls `launch.sh --backends local`, which restarts the copy with the file tracker and local code host, then `check-local-backends.sh` with `AIATM_TRACKER_FILE` pointing at the file under the copy's state directory.
The file holds the tickets in the format the stack started with (`.yaml` by default, or `.json`).
To cover the other format, set `AIATM_TRACKER_FILE` to a `.json` path in the environment before `launch.sh`.

## Gotchas

- Switching backends recreates the Temporal volume, so history from the mock backend run is gone.
- `stack.sh` refuses to switch while a run is open: the check cancels none, so cancel first.
- The branch and MR record a run leaves behind are harmless, and the next run uses a new branch.
