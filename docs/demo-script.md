# Demo script

> Show the ticket-to-MR agent to a colleague, in either profile, without narration.
> Every step says what to do and what you should see, so it can be followed cold.
> Setup lives in [repo-setup.md](repo-setup.md) and [dev-env-setup.md](dev-env-setup.md), and this page only adds what a demo needs on top of them.

Pick the part you need:

| Part | Profile | Needs | Takes |
|---|---|---|---|
| [1. The live happy path](#1-the-live-happy-path) | `live` | the sandbox token, a GPU, the local model | about 10 minutes |
| [2. Exception stories](#2-exception-stories-on-mock) | `mock` | Docker only | 2 to 4 minutes each |
| [3. Provider setups](#3-provider-setups) | `mock` or `live` | Docker only for the file tracker and local code host | about 5 minutes |
| [4. A narrow window](#4-a-narrow-window) | either | a browser | 2 minutes |

The `mock` profile has no network, no GPU and no token, so every part but 1 runs on any laptop with Docker.

## 0. Before you start

Do this once per machine, and the first time you demo a profile.

1. Finish [repo-setup.md](repo-setup.md): the `ai-atm` Docker network, `stacks/n8n/.env` and `stacks/ticket-agent/.env` with the same `AIATM_INTEGRATION_KEY`.
2. Install the web app once: `cd web && vp install`.
3. Start the web app in a second terminal and leave it running:

   ```bash
   cd web && vp dev
   ```

   Open http://localhost:5173.
   It proxies `/webhook` to n8n on `http://localhost`.
   Against an isolated copy of the stacks, start it with `AIATM_N8N_PROXY=http://localhost:15678 vp dev` (see [Running a second copy](dev-env-setup.md#running-a-second-copy)).
4. Use a window about 1280 px wide.
   The colour mode follows your system, and the `System` button in the header cycles system, dark and light.

What every part assumes you see in the header:

- A profile pill. `MOCK` on the mock profile, and `LIVE · github/github · ollama/gemma4:latest` (tracker, code host, implement model) on live.
  Point at it first, because it tells the audience whether the run is real.
- A `Runs` link, a `Dev` button and the colour mode button.

Two things to know while you demo:

- A run waits at a gate for as long as it takes.
  Closing the tab loses nothing, and the `Runs` list finds the run again (story [S11](#s11-close-the-tab-at-a-gate-and-come-back)).
- A run counts against an hourly cap of 5 starts.
  The `Runs this hour: n of 5` line on the Start page shows what is left.
  Bring the mock stack up with `AIATM_RATE_CAP_PER_HOUR=50` for the stories, except for [S9](#s9-the-hourly-run-cap).

## 1. The live happy path

A real local model fixes a real bug on GitHub, and the run ends with a pull request.
It uses the sandbox repo `AndoNorth/ai-atm-sandbox` and writes nothing anywhere else.

### 1.1 Prepare

1. Put the sandbox token in `stacks/ticket-agent/.env` as `AIATM_GIT_TOKEN` (see [The sandbox token](dev-env-setup.md#the-sandbox-token-live)).
   Never paste it into a terminal log, an issue or a pull request.
2. Start a local Ollama with the context the agent needs and bring the live stack up:

   ```bash
   ./scripts/ollama-private.sh start         # a private Ollama on 127.0.0.1:11500, context 32768
   AIATM_OLLAMA=host AIATM_OLLAMA_HOST_PORT=11500 ./scripts/stack.sh live up
   ```

   It leaves the Ollama on port 11434 alone.
   With your own Ollama on 11434, set `OLLAMA_CONTEXT_LENGTH=32768` for it and use `AIATM_OLLAMA=host ./scripts/stack.sh live up`.
3. Put the sandbox back to its seeded state, so the issues are open and unlabelled by earlier runs:

   ```bash
   ./scripts/reset-sandbox.sh
   ```

4. Reload http://localhost:5173.
   **You see:** the pill reads `LIVE · github/github · ollama/gemma4:latest`, and the Start page lists the six sandbox issues, grouped by project (`HOOK`, `BILL`, `AUTH`, `BUG`), each as `#<number>` and its title.

### 1.2 The run

| # | Do | You see |
|---|---|---|
| 1 | Pick `#5 BUG-403: Login page returns 500 when the email contains a plus sign`, then the `200k tokens` budget, then `Start run`. | The run page opens at `Running`. The Steps rail shows `Fetch ticket`, then `Plan`. The Tracker and MR strip says the ticket is `running`, in sync. |
| 2 | Wait under a minute (the first call loads the model). | The badge turns to `Waiting for approval`, and the action panel shows the plan and its confidence. `Approve` has the focus. |
| 3 | Click `Approve`. | The `Implement` step starts, and a folded `Agent activity` card appears. Open `Tool calls` to watch the agent read, edit and run the tests. It takes about two minutes on a RTX 5060 Ti. |
| 4 | When the badge turns to `Waiting for approval` again, read the panel. | A link to the pull request, the agent's summary, the commit count and the files it changed. The Tracker and MR strip shows the ticket as `in-review` and the pull request as open. |
| 5 | Open `Open the merge request`. | The pull request on GitHub, from a branch `agent/<issue>-<suffix>`, with the diff the panel listed. |
| 6 | Back on the run page, click `Approve`. | The badge turns to `Completed`, a `Result` card links to the pull request, and the ticket reads `done`. The ticket on GitHub has a comment from the agent with the pull request link. |

The pull request stays open and unmerged, on purpose.
`./scripts/verify-sandbox.sh 5` prints what GitHub holds for the issue, independent of the app.

### 1.3 After the take

```bash
./scripts/reset-sandbox.sh        # closes the pull request, deletes the branch and the comment, resets the labels
./scripts/ollama-private.sh stop  # only if you started it
./scripts/stack.sh live down
```

Or run the whole happy path unattended: `./scripts/live-pass.sh --ticket BUG-403` (see [The live pass loop](dev-env-setup.md#the-live-pass-loop-reset-run-verify)).

### 1.4 Two live extras

- **Questions.**
  Start `#6 BUG-404: Fix the flaky thing in checkout`.
  The run stops at `Waiting for your answer` with questions, and a plan that reflects your answers follows.
  The story on `mock` is [S1](#s1-the-agent-asks-questions).
- **The tracker is a projection.**
  While a run waits at a gate, change the issue's `agent:*` label on GitHub by hand.
  Within 20 seconds (or at `Check now`) the Tracker and MR strip shows the ticket status next to the expected one with a reason, and a `Reapply status` button.
  The run itself is unaffected, and `Reapply status` writes the expected label once.

## 2. Exception stories on mock

Bring the mock stack up and keep the web app open:

```bash
AIATM_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
```

Reload http://localhost:5173 and check the pill reads `MOCK`.
Between stories, reset the mock tracker and code host from the `Dev` drawer (`Reset data`, then `Confirm reset`), or `curl -X POST http://localhost:8000/_admin/reset`.

The mock issues are numbered in seed order, so a story names the ticket by its number:

| Ticket | Number | What it does on mock |
|---|---|---|
| `HOOK-102`, `BILL-203`, `AUTH-303`, `BUG-401`, `BUG-403` | 2, 7, 11, 13, 15 | Small. The agent applies a canned patch, so the merge request has real changes. |
| `HOOK-101`, `HOOK-104`, `BILL-202`, `AUTH-302`, `AUTH-304`, `BUG-402` | 1, 4, 6, 10, 12, 14 | No canned patch, so the merge request holds one file, `agent-notes/<number>.md`, with the plan. |
| `HOOK-103`, `BILL-201`, `AUTH-301` | 3, 5, 9 | Large. The first implement step uses up its whole allowance and stops, on any budget. |
| `BILL-204` | 8 | Flaky merge request. The first call to open the pull request fails once, then works. It has no canned patch. |
| `BUG-404` | 16 | Vague. The plan step asks questions first. |

Every story starts from the Start page: pick the ticket, pick a budget, `Start run`.
`200k tokens` is the right budget unless a story says otherwise.

### S0. The happy path on mock

1. Pick `#2 HOOK-102` and `200k tokens`, then `Start run`.
   **You see:** `Running`, then within a few seconds `Waiting for approval` with a plan (`1. Read the affected code`, `2. Make the change`, `3. Add tests`).
2. Click `Approve`.
   **You see:** the `Implement` and `Open MR` steps finish, and the badge is `Waiting for approval` with a merge request panel: `1 commit · 3 files changed`, listing `docs/webhooks.md`, `src/acme/webhooks.py` and `tests/test_webhooks.py`.
3. Click `Approve`.
   **You see:** `Completed`, the `Result` card with a link to the merge request, and the ticket as `done` and in sync.
   A finished ticket leaves the Start page until the data is reset, so use another ticket for the next story.

### S1. The agent asks questions

1. Start `#16 BUG-404`.
   **You see:** `Waiting for your answer`, and a panel `The agent has questions` with three numbered questions, each with a text area and a `Use your best judgement` chip.
2. Type an answer into the first, and click the chip under each of the others.
   **You see:** `Send answers` stays disabled until all three have an answer.
3. Click `Send answers`.
   **You see:** the rail shows `Answer` and `Plan #2` with your answers in quotes, and the new plan ends with `4. Follow the answers given: ...`.
4. Approve the plan and the merge request as in S0.

### S2. Reject the plan

1. Start any small ticket (`#2`), and at the plan gate click `Reject`.
   **You see:** a dialog `Reject the plan` with three chips (`Too vague`, `Wrong scope`, `Missing tests`) and a text area.
2. Click `Too vague`, then `Send and re-plan`.
   **You see:** the rail gains `Plan #2` with the feedback in quotes, and a new plan that quotes the feedback waits at the gate again.

### S3. Ask for changes on the merge request

1. Take a run to the merge request gate (S0, step 2) and click `Request changes`.
2. Click `Missing tests` and `Send and rework`.
   **You see:** the rail gains `Implement #2`, `Open MR #2` and `Review MR #2`, and at the next gate the panel says `2 commits · 1 file changed` with a note file `agent-notes/rework-1.md`.
   The pull request is the same one, with a new commit on the same branch.

### S4. Budget exceeded, then Extend or Cancel

1. Start `#3 HOOK-103` with `100k tokens`, and approve the plan.
   **You see:** within a few seconds the badge turns to `Budget exceeded`.
   The panel reads `The implement step used 90,000 of its 90,000 tokens and stopped before it was done`, with `Tokens to add` pre-filled with `90000` and an `Extend` button.
   In the rail the `Implement` step shows a coin icon and `Stopped: budget exhausted` in purple, because it ran out of allowance and did not fail.
2. Click `Extend`.
   **You see:** `Running`, then the merge request gate with `2 commits`.
   The rail gains `Implement #2`, `Open MR` and `Review MR`, and the `Plan` step does not run again, so it is not paid for twice.
3. For the other ending, start `#5 BILL-201` the same way and click `Cancel run`, then `Yes, cancel it` at the budget gate.
   **You see:** `Cancelled`, and the ticket back to `ready`.

### S5. A flaky step is retried

1. Start `#8 BILL-204`, approve the plan, and watch the rail as `Open MR` runs.
   **You see:** for about three seconds the badge turns to `Retrying` and a notice reads `Retrying open mr: attempt 2 of 5`, with the last error `Server Error` and the time of the next try.
   Then the run goes on to `Waiting for approval` with its merge request.
   Afterwards the `Open MR` step shows a duration of about three seconds, which is the wait of the retry.

### S6. A service outage that outlasts the retries

1. Open `Dev`.
   Under `Failure injection` pick target `tracker`, mode `503`, choose `until cleared`, and click `Inject`.
2. Start `#2`.
   **You see:** `Retrying`, with `Retrying fetch ticket: attempt 3 of 5`, `Last error: injected 503` and `Next try in 5s.`
   The tracker answered with an error, so the run cannot read its ticket.
3. Wait about a minute.
   **You see:** `Failed`, and a panel `The run failed at Fetch ticket.` with the last error (`injected 503`), and `4 retries` on the `Fetch ticket` step.
   The `Runs` list names the run `Ticket 2`, because it never read its ticket.
4. In `Dev` click `Clear all`.
   Start `#2` again, and while it retries click `Cancel run`, then `Yes, cancel it`: the run ends `Cancelled` within seconds, and the retries stop.
   Inject `503` again first to see that.

### S7. Pause and resume

1. Open `Dev` and drag the `tracker` latency slider to about 5000 ms.
2. Start `#2`, and click `Pause` while the run shows `Running`.
   **You see:** the button reads `Pausing...`, and when the step in flight finishes the badge turns to `Paused`, with `Resume`.
3. Click `Reset latency` in `Dev`, then `Resume`.
   **You see:** `Running`, and then the plan gate.

### S8. The shared inference limit

1. In `Dev`, under `Inference limit`, type `300` in `Tokens per minute` and click `Set`.
2. Start `#1` and wait for the plan gate.
   **You see:** the plan (about 440 tokens, over the limit) and a banner under the header: `Inference limit reached, runs pause at their next model call until HH:MM.`
   A new start on the Start page is refused with `The shared inference limit is reached, so no run can start for ...`.
3. Click `Reject`, then `Too vague`, then `Send and re-plan`.
   **You see:** the badge turns to `Paused`, and the panel reads `The shared inference limit was reached, so this run stopped before its next model call. Resume unlocks at HH:MM:SS (in 18s).`
   `Resume` stays locked until the countdown ends.
4. Wait for the minute to pass.
   **You see:** the banner goes and `Resume` unlocks. Click it, and the run re-plans.
5. Put the limit back to `600000` in `Dev`.

### S9. The hourly run cap

1. Bring the stack up with a cap of one more than it has used:

   ```bash
   AIATM_RATE_CAP_PER_HOUR=<used + 1> ./scripts/stack.sh mock up
   ```

   `used` is the `Runs this hour: n of ...` number on the Start page.
2. Start one run, then try another.
   **You see:** `Run cap reached: n of n runs started in the last hour. The next slot frees up in ...`.
   Your ticket and budget stay selected, and no run was created.

### S10. The worker goes offline

1. Stop the worker: `docker stop ticket-agent-worker-1`.
2. Wait about 75 seconds with a run open at a gate.
   **You see:** a banner `Worker offline, runs are safe.`, the run page says `This run cannot be read while the worker is offline`, and the `Runs` list shows the run as `Offline` with its spend as `unknown`.
   A new start is refused: `The worker is offline, so nothing was started. Runs already going are safe.`
3. Start the worker again: `docker start ticket-agent-worker-1`.
   **You see:** the banner goes and the run is back at its gate, as it was left.

### S11. Close the tab at a gate and come back

1. Take a run to a gate (the plan gate is enough), and close the browser tab.
2. Open http://localhost:5173/runs.
   **You see:** the run in the list with its badge, its ticket, the step it is at (`At Approve plan`) and its spend.
   Click the `Needs you` filter to see only the runs waiting for a person.
3. Click the run.
   **You see:** the gate, still waiting, with its action focused.

### S12. A ticket that already has a run

A ticket with a run leaves the Start list as soon as the page reloads, so this needs a Start page that is out of date.

1. Open the Start page in two tabs.
2. In the first, start `#2`.
3. In the second, without reloading, pick `#2` and any budget, and click `Start run`.
   **You see:** `This ticket already has a run in progress. Open it`, and the link goes to the run from the first tab.

### Check the whole mock profile in one command

```bash
AIATM_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
./scripts/check-ticket-agent.sh
```

It runs the gated run, rejection, change request, questions, the flaky merge request and a failing run through n8n and Temporal, and ends with `All checks passed.`

## 3. Provider setups

The demo covers the providers that exist.
Each one ends with the same run as S0 and the same merge request panel, so the audience sees that only the backend changed.

### 3.1 GitHub tracker and GitHub code host

This is part 1 on `live`, and part 2 on `mock` (the mock serves GitHub's own field names, so the same workflows run in both).
There is nothing more to set up.

### 3.2 File tracker and local code host

No account, no token and no GPU on `mock`.
The tickets come from a file you can edit while the stack runs, and the merge request is a record next to a bare git repo.

1. Bring it up:

   ```bash
   AIATM_TRACKER_BACKEND=file AIATM_CODEHOST_BACKEND=local AIATM_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
   ```

   **You see:** the pill reads `MOCK`, and the Start page lists the tickets of `stacks/ticket-agent/data/tickets/tickets.yaml` (a copy of the sample in `seeds/file-tracker/`).
2. Add a ticket by hand: append an item to that file with `id`, `key`, `title`, `body` and `status: ready` (copy an existing one) and save it.
   Reload the Start page.
   **You see:** your ticket in the list.
3. Run it as in S0.
   **You see:** the same two gates, and at the end `Completed`, with the ticket `done` and the merge request `open`, both in sync.
   There is no merge request page for a local repo, so the gate panel has no link to open.
   A ticket without a canned patch gets a note file, `agent-notes/<id>.md`, as its change.
4. Look at what changed on your machine:
   - The ticket in the file has `status: done` and a comment from the agent under `comments` that names the branch (`agent/<id>-<suffix>`), and your yaml comments are kept.
   - The branch holds the commit and `main` did not move:

     ```bash
     docker exec -u 10001 ticket-agent-local-backend-1 git -c safe.directory='*' -C /local-git/repo.git log --oneline main..agent/<branch>
     ```

     The branch name is in the comment. Replace `ticket-agent-local-backend-1` with your project's container name if you use a stack suffix.
5. `./scripts/check-local-backends.sh` runs this end to end and puts the file back as it found it.

Details and the merge step are in [Local backends](dev-env-setup.md#local-backends-no-account).
With a local Ollama, `AIATM_TRACKER_BACKEND=file AIATM_CODEHOST_BACKEND=local ./scripts/stack.sh live up` is the whole live demo on one machine, without GitHub.

### 3.3 GitLab code host

> Verified against the mock GitLab, and against the real sandbox project with a canned model and the fake harness.
> A real model editing the repo on GitLab has not been run.

With no account, the merge request goes to the mock GitLab (`mock/sandbox`) and the tracker stays the mock GitHub:

1. `AIATM_CODEHOST_BACKEND=gitlab ./scripts/stack.sh mock up`
2. Open http://localhost, pick a ticket, a budget, and approve the plan.
   The merge request gate links the merge request on the mock GitLab (`http://mock-gitlab.test/mock/sandbox/-/merge_requests/<n>`, a name that does not resolve outside the mock).
3. The "Tracker and MR" card shows the ticket status and the merge request state, `open`, in sync.
   The mock GitLab has no CI of its own, so to see the checks set a pipeline status on the run's branch, then press Check now:

   ```bash
   curl -X POST http://localhost:8000/_admin/gitlab/merge-request -H 'Content-Type: application/json' \
     -d '{"branch": "agent/<id>-<suffix>", "pipeline": "success"}'
   ```

   The row reads `open · checks passing`.
   `running` reads `checks pending` and `failed` reads `checks failing`.
4. Ask for changes at the merge request gate: the agent pushes another commit to the same branch and updates its one note on the merge request, so GitLab holds one merge request and one note.
5. `AIATM_CODEHOST_BACKEND=gitlab ./scripts/check-ticket-agent.sh` runs this end to end, and `./scripts/check-gitlab.sh` checks what GitLab holds.

Against the real sandbox project (the GitHub tracker cannot share the one token, so use the file tracker):

1. Put a token with the permissions in [the GitLab sandbox project](dev-env-setup.md#the-gitlab-sandbox-project-live) in `stacks/ticket-agent/.env` as `AIATM_GIT_TOKEN`.
2. `AIATM_CODEHOST_BACKEND=gitlab AIATM_TRACKER_BACKEND=file GITLAB_PROJECT=<group>/<name> ./scripts/stack.sh live up`
3. Start a run on a ticket and approve the plan.
   The merge request gate links the merge request on gitlab.com, and GitLab holds one open merge request for `agent/<id>-<suffix>`.
4. Request changes: the branch gets a second commit and the merge request gets one note per round (`Rework 1`, then `Rework 2`), which a retry of the same round updates in place.
5. Approve: the ticket is `done`, and its comment links the merge request.
   The merge request stays open for a person to merge.
   `Merge request open · checks passing` appears on the strip when the project has a pipeline that passed.

### 3.4 JIRA tracker (read-only)

Tickets come from JIRA through `acli`, the agent never writes to JIRA, and only tickets that carry the `aiatm-sandbox` label are offered.
The mock profile runs a fake `acli` over the mock JIRA, so it needs no account.

1. Bring it up:

   ```bash
   AIATM_TRACKER_BACKEND=jira ./scripts/stack.sh mock up
   ```

   **You see:** the Start page lists the labelled tickets only (the keys, such as `HOOK-102`), and the unlabelled `HOOK-101` is not there.
2. Run `HOOK-102` as in S0 and approve both gates.
   **You see:** `Completed`.
   The Comment step reads `Skipped` with the read-only reason, and the Tracker and MR strip says the tracker is read-only, lists each skipped write, and shows the merge request open and in sync, with no `Reapply status`.
3. The ticket in JIRA is untouched: a person moves it.
4. `./scripts/check-jira-tracker.sh` runs this end to end and proves the mock JIRA is byte for byte the same afterwards.

The live run uses the owner's `acli` login: [the JIRA tracker](dev-env-setup.md#the-jira-tracker-acli).

## 4. A narrow window

Resize the browser to under 720 px wide (or open the page on a phone through the dev server).

1. On the Start page the ticket list and the budget stack in one column.
2. On a run page the action panel is first, and `Steps` is one line (`Step 3 of 7: Approve plan`) that opens the list.
   `Pause` and `Cancel run` stay in a bar at the bottom of the window while you scroll.
3. The `Runs` list shows one run per block: the ticket, the badge, and a line with the step, the spend and the start time.
4. `Dev` opens full screen, and `Close` returns.

## 5. If something looks wrong

| You see | Cause and fix |
|---|---|
| The page is empty or says `Could not load tickets: The server answered 502` | n8n is not up on the port the dev server proxies to. Check `docker ps`, and `AIATM_N8N_PROXY`. |
| `Could not load the Dev API` | The `api-dev-*` workflows are not deployed. Run `./scripts/deploy-workflows.sh`. |
| The pill is missing | The profile call failed, and the page still works. Reload after n8n is up. |
| Start answers `harness_refused`, shown as a sentence | The runner refuses a Claude subscription token. Unset `CLAUDE_CODE_OAUTH_TOKEN`. The product agent never runs on one. |
| A live run sits at `Plan` for a long time | The first call loads the model, which can take close to a minute. `ollama ps` shows the context it loaded with: it must be 32768. |
| A story needs a clean slate | `Reset data` in `Dev` (mock), or `./scripts/reset-sandbox.sh` (live). Open runs hold their tickets: cancel them first. |
