# Local backends

The `file` tracker and the `local` code host: one small FastAPI service that answers the operations of [the port contract](../../workflows/backends/README.md) with no account and no token.
Tickets come from a json or yaml file, and a merge request is a record next to a bare git repo.
It is also the shortest model to copy for another backend that is not an n8n folder.

- **Verify.**
  `./scripts/check-ports.sh` against its URL, and `./scripts/check-local-backends.sh` for the end-to-end run through n8n.
  Both are described under "Using it" below.

## How it is built

`python/local_backend/` is one small FastAPI service with two groups of routes, `POST /<operation>` with `X-Integration-Key`, answering the contract above and its error shape.
`SFCT_TRACKER_BACKEND=file` turns on the tracker group, `SFCT_CODEHOST_BACKEND=local` the code host group, and a group that is not selected has no routes.
`stack.sh` adds the `file-tracker` and `local-git` compose profiles from those two values and points the base URLs at `http://local-backend:8300`.
Nothing else changes: the workflows, the worker and the web app run as they do for GitHub.

The tracker reads `SFCT_TRACKER_FILE`, and the extension picks the format.
The sample files are `seeds/file-tracker/tickets.yaml` and `tickets.json`, one item for each live seed, with the `id` equal to the name of its canned patch.

```yaml
tickets:
  - id: HOOK-102              # required, [A-Za-z0-9._-]{1,64}, unique
    key: HOOK-102             # display string, defaults to id
    title: Sign webhook payloads with HMAC-SHA256
    body: Markdown body.
    status: ready             # ready | running | needs-input | in-review | done | failed, absent means none
    type: Story               # type, priority and project are optional
    labels: ["sim:small"]
    acceptance_criteria: ["Header is the hex HMAC-SHA256 of the raw body"]
    comments: []              # written by the agent: {id, body, marker, at}
```

- The file is read on every request, so a hand edit shows on the next one, and a status or comment write replaces the file by an atomic rename under a lock.
  A person saving in the same instant can lose one of the two edits, so run one instance.
- A yaml file keeps its comments when the service rewrites it.
- An item with a missing or repeated `id`, an unknown `status` or no `title` fails every operation with a non-retryable 422 that names the item.
- `Ticket.url` is null, and only items whose `status` is `ready` are listed as ready.

The code host keeps `SFCT_LOCAL_GIT_DIR` with `repo.git` (the bare repo the runner clones and pushes to) and `mrs/` (one JSON file per MR, `id` is the branch with `/` replaced by `-`).

- `codehost-open-mr` returns the record for the branch when there is one, so the same branch twice is one MR, and it refuses a branch that is not in the repo.
- `codehost-get-mr` reads the head from the branch ref and reports `merged` when the branch tip is an ancestor of the base and has moved since the MR opened.
  `url` is null, so a person reviews with `git diff` in the repo.
- A person merges by working in the bare repo directly, as the repo's owner, because the hook only stops pushes:
  `docker exec -u 10001 ticket-agent-local-backend-1 git -c safe.directory='*' -C /local-git/repo.git update-ref refs/heads/main refs/heads/agent/<branch>` fast-forwards main, and the MR then reads `merged`.
- Isolation, because a path remote has no token and no branch protection: the runner mounts the `repo.git` volume and not `mrs/`, the seed step (`python -m local_backend.seed`, the one-shot `local-git-init` service) gives `repo.git` to the runner's user (10001) with no group or other write bit, and installs a `pre-receive` hook that rejects a push to the base branch.
  A harness process running as any other user cannot write the repo, and the runner itself cannot move the base branch.
  The real harness runs as its own user (uid 10002), so it cannot write the repo.

The service runs as the host user (`SFCT_LOCAL_UID`) so the ticket file a person edits stays theirs after a rewrite, and its directory is bind-mounted whole because a rewrite renames over the file.
Under rootless Docker the host user is uid 0 inside the container, so `stack.sh` runs the service as 0 there and as `id -u` elsewhere.

## Using it

The tracker and the code host can both run on this machine, with no GitHub account and no token: tickets come from a json or yaml file, and the MR is a record next to a bare git repo.
With the `live` profile and a local Ollama that is the whole demo on one machine, and with `mock` it needs no GPU either.

```bash
SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local ./scripts/stack.sh mock up
```

`stack.sh` adds the `file-tracker` and `local-git` compose profiles, which run `local-backend` (described above), and sets the base URLs, the runner's clone URL and its volume.
The two values are independent, so `SFCT_TRACKER_BACKEND=file` with a GitHub code host works too, and so does `SFCT_CODEHOST_BACKEND=local` with a GitHub tracker.

- **The ticket file.**
  `SFCT_TRACKER_FILE` is the path on this host, default `stacks/ticket-agent/data/tickets/tickets.yaml`.
  When it does not exist `stack.sh` copies the sample of the same name from `seeds/file-tracker/` (`tickets.yaml` or `tickets.json`), so `SFCT_TRACKER_FILE=$PWD/todo.json` starts from the json sample.
  The extension picks the format, and the file is yours to edit while the stack runs: a ticket added to it shows on the Start page after a refresh.
  The agent changes `status` as the run moves and adds its comments under `comments`, and a yaml file keeps its own comments.
  The file's directory is mounted into `local-backend`, which runs as your user, so the file stays editable by you.
  Only items with `status: ready` appear on the Start page.
- **The repo.**
  `local-git-init` creates the bare repo from `seeds/sandbox-package/` on a volume the first time, and keeps its commits after that.
  The runner clones and pushes to it by path and holds no token.
  It mounts the repo volume only, never the MR records.
  Pushes to `main` are rejected by a `pre-receive` hook, so the run's branch is the only thing that moves, and `local-backend` records the MR for it.
  There is no web page for a local MR: the run page shows its state, and a person reviews with `git diff main..agent/<branch>` in the repo.
  To merge, fast-forward the base branch with the `update-ref` command under "How it is built".
  The MR then reads `merged`, and the Tracker and MR strip flags it, because a completed run expects its MR open.
- **Checks.**
  `./scripts/check-ports.sh http://localhost:8300 http://localhost:8300 --ticket HOOK-102 --branch <a branch in the repo>` is the port contract against `local-backend`.
  A branch to give it, a fresh one each time because the MR record of an earlier check stays behind: `docker exec -u 10001 ticket-agent-local-backend-1 git -c safe.directory='*' -C /local-git/repo.git branch check-ports-$(date +%s) main`.
  `./scripts/check-local-backends.sh` runs the end-to-end acceptance through n8n: a hand-added ticket on the Start page, a run through both gates, the status and comment in the file, and an MR record whose branch holds the commit while `main` stays put.
  Run it once per file format (`SFCT_TRACKER_FILE=...tickets.json ./scripts/stack.sh mock up`, then again with the yaml).
  It puts the ticket file back as it found it.
- **Isolation.**
  The repo belongs to the runner's user (10001) and has no group or other write bit, so a harness process running as another user cannot write it, and nothing in the runner can move `main`.
  `docker run --rm -u 10002 -v ticket-agent_local_repo:/r --entrypoint sh ticket-agent-agent-runner -c 'touch /r/x'` shows the refusal (the volume and image names carry the stack's project prefix).
  The real harness runs as that other user (10002), so it cannot write the repo either.
- **Known limits.**
  The ticket file and the MR records are written by one instance with a lock, and a person saving the file in the same instant as a status write can lose one of the two edits.
  A run's branch and MR record stay in the volumes after a run: remove them with `docker compose -p ticket-agent down -v` (or the project suffix you use).
  A path remote has no CI, so `Mr.ci` is absent.

The setup guide for the whole stack is [docs/guides/dev-env-setup.md](../../docs/guides/dev-env-setup.md).
