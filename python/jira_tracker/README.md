# JIRA tracker

The `jira` tracker backend: a small service that answers the tracker operations of [the port contract](../../workflows/backends/README.md) from JIRA, read-only, through `acli`.

- **Intent.**
  Show a team's real tickets on the Start page and run the agent on them, without the agent ever writing to JIRA.
- **Contract.**
  The same operations as every tracker.
  It reads through `acli jira workitem view` and `acli jira workitem search` and nothing else, only for tickets that carry an opt-in label, scoped further by a base JQL.
  `tracker-comment` and `tracker-set-status` answer the read-only result and write nothing.
- **Cache.**
  A read-through cache keeps what `acli` printed for each read (`cache.py`): a fresh entry is served without a call, a stale entry is served when JIRA is unreachable or rate limiting, and in replay mode nothing is ever asked of JIRA, so a snapshot shows with no login.
  Each listing carries a stamp (`read_at`, `cached`, `stale`), and `tracker-cache-evict` drops one ticket's entries or all of them.
  The settings are under "The read cache and the replay" below.
- **Verify.**
  `./scripts/check-jira-tracker.sh` is the end-to-end check on the mock profile, `./scripts/check-ports.sh` passes against the service with its read-only branch, and `python/tests/jira_tracker/` has the unit tests, including the proof that every write is refused before a process starts.
- **Files.**
  `acli.py` is the allowlist, `scope.py` reads the scope file, `mapping.py` maps `acli --json` output to a Ticket, `cache.py` is the read cache, `tracker.py` implements the operations, and `bin/fake-acli` answers the two commands from the mock JIRA.

## Setup and settings

Setting `SFCT_TRACKER_BACKEND=jira` takes tickets from JIRA through `acli`, the Atlassian command line, and never writes to JIRA.
Only tickets that carry the `aiatm-sandbox` label are in play: a listing holds no other, and a read of another one answers as if it did not exist.
The agent does not move the ticket or comment on it, so a person moves it to its next state.
`tracker-comment` and `tracker-set-status` answer a defined read-only result (`{"read_only": true, "applied": false}`, not an error).
The run records each such write as skipped: the Comment step reads Skipped, the run's `skipped` list names every write, and the Tracker and MR strip says the tracker is read-only.
The code host still opens the pull request, and its link reaches people through the pull request and the run page.

`stack.sh` adds the `jira-tracker` compose profile, which runs `python/jira_tracker` in an image that holds `acli`.
The service can only run the two read commands `acli jira workitem view` and `acli jira workitem search`, and refuses everything else (`python/jira_tracker/acli.py` holds the allowlist, and `python/tests/jira_tracker/test_acli.py` proves that creating, editing, transitioning, commenting and deleting are rejected before a process starts).

- **Mock.**
  `SFCT_TRACKER_BACKEND=jira ./scripts/stack.sh mock up` runs a fake `acli` over the mock JIRA, so it needs no account, login or network.
  `./scripts/check-jira-tracker.sh` is the end-to-end check, and `./scripts/check-ports.sh` passes against the service too, with its read-only branch.
- **Live.**
  The owner logs in once on this machine with `acli jira auth login`, which writes `~/.config/acli/jira_config.yaml`.
  `stack.sh live up` mounts that directory read-only at `/acli-login` in the `jira-tracker` container, which runs as your user.
  The service copies it into a private `tmpfs` at `/acli-home` (mode 0700), because `acli` may want to write beside its login, and the original is never touched.
  `SFCT_ACLI_CONFIG_DIR` points at another directory, and no token or password is ever put in an environment variable.
- **Settings.**
  `SFCT_JIRA_BASE_JQL` (or `base_jql` in the scope file) is required and scopes every read, for example `project = STX`.
  The sandbox label is always added to it.
  `SFCT_JIRA_SANDBOX_LABEL` (default `aiatm-sandbox`), `SFCT_JIRA_SITE_URL` (the base of the ticket links) and `SFCT_JIRA_ACCEPTANCE_FIELD` (a custom field id such as `customfield_10100`, otherwise an "Acceptance criteria" list in the description) are optional.
- **The `acli` version.**
  The `acli` binaries (1.3.41-stable, amd64 and arm64) are vendored in `vendor/acli`, because Atlassian publishes only a `latest` URL and this repository is private.
  The image build checks them against `vendor/acli/SHA256SUMS`.
  To move to a newer one, follow `vendor/acli/README.md`.
- **The live command.**
  `SFCT_TRACKER_BACKEND=jira SFCT_JIRA_BASE_JQL='<your project clause>' SFCT_JIRA_SITE_URL=https://<site>.atlassian.net ./scripts/stack.sh live up`
- **What read-only rests on.**
  An `acli` login is not read-only: the OAuth login asks for scopes such as `write:jira-work` and `manage:jira-project`, and an API-token login carries everything the account may do.
  Read-only is therefore enforced by the allowlist in this repo and by nothing in JIRA.
  Once the organisation approves `acli`, log in with a dedicated account that holds only the Browse permission on the project, so that JIRA itself refuses a write even if this code were wrong.
- **Organisation approval.**
  `acli` needs the organisation's approval before anyone can log in, so the live `acli` run and the real `acli --json` output have not been run.
  `acli jira auth login` on a machine without a browser opener fails with `authentication failed`, so use `--web` on a machine that has one, or an API token with `--site`, `--email` and `--token`.
- **Known limits.**
  The mapping of the `acli --json` output (a REST-shaped issue, the description as text or Atlassian Document Format) was written against the documented shape and the fake, and is checked against the real JIRA only by the live run.
  Without a `status_map` (below) a ticket has no agent status in JIRA, so every labelled ticket is listed as ready, whatever its JIRA status.
- **The scope file.**
  `SFCT_JIRA_CONFIG_FILE` names a YAML file, read from the directory `SFCT_JIRA_CONFIG_DIR` (mounted read-only at `/jira-config`), that says which part of JIRA the agent looks at and how a JIRA status reads in the neutral vocabulary.
  It only changes the JQL sent to the two allowed reads, so nothing in it can start a write.
  Its keys are `base_jql`, `opt_in_labels` (a ticket with any one of them is in play, never empty, `aiatm-sandbox` by default), `dispatch_statuses` (the JIRA statuses a ticket is offered from, `To Do` by default), `demo_no_label`, `site_url`, `fields` (`team` and `acceptance`, custom field ids), `status_map`, `groups`, `sprints`, `default_sprint`, `list_limit` (500 at most), `cache_ttl_s`, `cache_file` and `source`.
  The `SFCT_JIRA_*` settings win over the file: `SFCT_JIRA_BASE_JQL`, `SFCT_JIRA_SANDBOX_LABEL` (one label, or several separated by commas), `SFCT_JIRA_SITE_URL`, `SFCT_JIRA_ACCEPTANCE_FIELD`, `SFCT_JIRA_GROUP`, `SFCT_JIRA_SPRINT`, `SFCT_JIRA_LIST_LIMIT`, `SFCT_JIRA_DEMO_NO_LABEL`, `SFCT_JIRA_CACHE_TTL_S`, `SFCT_JIRA_CACHE_FILE` and `SFCT_JIRA_SOURCE`.
  - Only a ticket in a dispatch status is ever listed as ready, so Done, Rejected and In Progress tickets are not offered, and a ticket a person moves out of `To Do` drops off the Start page (a run that already holds it carries on).
    `get_issue` still enforces the label, but not the status.
  - `status_map` maps a JIRA status name to a neutral status, for example `To Do: ready`, `In Progress: running`, `Done: done`.
    The Start page lists the tickets of the neutral status `ready`, so only `To Do` tickets can be dispatched, and each shows its JIRA status as its badge.
  - `groups` maps a name to a JQL fragment, for example one per team (`cf[10001] = "<team id>"`).
    Every group is in play unless `SFCT_JIRA_GROUP` picks one, and the Start page shows one section per team, named by the team field.
  - `sprints` maps a name to a JQL fragment (`sprint in openSprints()` for the active sprint, `sprint is EMPTY` for the backlog), and `default_sprint` or `SFCT_JIRA_SPRINT` picks the one in play.
  - A listing holds at most the larger of the caller's limit and `list_limit`, so a board is not cut at a default page.
- **The read cache and the replay.**
  With `cache_ttl_s` above 0 the service keeps what `acli` printed for each read, so looking at the board does not ask JIRA every time, and it serves the last answer when JIRA is unreachable or rate limiting.
  `cache_file` keeps the entries between restarts (name a file in `/jira-cache`, which is a scratch directory).
  With `source: cache` nothing is ever asked of JIRA: only the entries in the cache file are served, and anything else answers as an unknown ticket.
  That shows a snapshot with no login.
  Make a snapshot by running a live stack once with `SFCT_JIRA_CACHE_TTL_S` set and a `cache_file`, then copy the file into `SFCT_JIRA_CONFIG_DIR` and start with `SFCT_JIRA_SOURCE=cache`.
  A snapshot holds real ticket text, so keep it out of git.
- **The demo setting.**
  `SFCT_JIRA_DEMO_NO_LABEL=1` (or `demo_no_label: true`) waives the opt-in label, so a board can be compared by eye without labelled tickets, and the service logs a warning that says so.
  It is the only way to an empty `opt_in_labels`.
  The live profile refuses it, in `stack.sh` and again in the service, and real runs always filter by label.
- **The mock JIRA.**
  The mock profile reads `seeds/jira-scope.yaml`: the mock tickets have a Backend or Infrastructure team, an active sprint or the backlog, and three labelled tickets a person has already moved on (Done, Rejected, In Progress), which are never offered.
- **A person moves the ticket.**
  When a run skips a status write, the skip names the JIRA status the agent wanted (`wanted`, the first JIRA status that maps to the neutral one).
  The Tracker and MR strip shows it as "Next in the tracker: move STX-1 to Done.", so the person knows what to do in JIRA.

## Applying the JIRA backend to your own workspace

This is the general recipe for pointing the JIRA tracker at any JIRA Cloud workspace, whatever its project keys, teams and workflow states are called.
The placeholders below (`<site>`, `PROJ`, `customfield_NNNNN`) are yours to fill in, and none of the steps writes to JIRA.

1. **Find the site, the project and the base JQL.**
   The site is the host of your JIRA URL: `https://<site>.atlassian.net`, and `site_url` in the scope file makes the ticket links.
   The project key is the prefix of a ticket key (`PROJ` in `PROJ-123`).
   The base JQL says which tickets the agent may ever look at, for example `project = PROJ`, or `project in (PROJ, OPS)`.
   Try it in the JIRA search box first: the list it shows is the widest list the agent can offer.
   Leave out any `ORDER BY`: the service adds `ORDER BY key ASC`, and keeps one you write.
2. **Find the team field id, if you group by team.**
   Open one ticket's JSON, for example `https://<site>.atlassian.net/rest/api/3/issue/PROJ-123?expand=names` in a browser that is logged in, and look for the field whose name is "Team".
   Its key is `customfield_NNNNN`, and its value is an object with an `id` and a `name`.
   The same JSON read at `https://<site>.atlassian.net/rest/api/3/field` lists every custom field with its name.
   A group is then the JQL fragment `cf[NNNNN] = "<team id>"`, with the `id` from the value, one group per team.
   Any other field fits the same way: a component is `component = "Name"`, and a label is `labels = "name"`.
   The Start page names each section by the `name` that the team field holds, and a ticket with no team value is shown under its project key.
3. **Find the status names.**
   The names of the workflow states are in `https://<site>.atlassian.net/rest/api/3/project/PROJ/statuses`, or in the board's columns.
   Write them exactly as JIRA spells them, including case and spaces, because they go into the JQL as `status in ("Selected for Development")`.
4. **Write the scope file.**
   Put it in a directory of its own (it is mounted read-only), and name the directory and the file with `SFCT_JIRA_CONFIG_DIR` and `SFCT_JIRA_CONFIG_FILE`.
   ```yaml
   base_jql: project = PROJ
   opt_in_labels: [aiatm-sandbox]        # never empty: a person puts the label on a ticket to hand it to the agent
   site_url: https://<site>.atlassian.net
   fields:
     team: customfield_NNNNN             # omit when you do not group by team
     acceptance: customfield_MMMMM      # omit when criteria live in the description
   dispatch_statuses: ["Selected for Development"]   # the only states a ticket is offered from
   status_map:                           # JIRA state -> the neutral vocabulary
     "Selected for Development": ready
     "In Progress": running
     "In Review": in-review
     "Closed": done
     "Won't Do": failed
   groups:
     team-a: cf[NNNNN] = "<team a id>"
     team-b: cf[NNNNN] = "<team b id>"
   sprints:
     active: sprint in openSprints()
     backlog: sprint is EMPTY
   default_sprint: active
   list_limit: 200
   ```
   `dispatch_statuses` is the whole answer to "which tickets may the agent start on": a ticket in any other state is never offered.
   `status_map` only translates names. The neutral states are `ready`, `running`, `needs-input`, `in-review`, `done` and `failed`, and a JIRA state that is not listed reads as no status.
   The first JIRA state mapped to a neutral state is what the run tells a person to move the ticket to ("Next in the tracker: move PROJ-123 to Closed."), so list the one you want first.
   Map a state only when it means what the neutral state says: a workflow with two review states maps both to `in-review`.
5. **Pick what is shown.**
   With no `SFCT_JIRA_GROUP` every group is shown, one Start page section per team.
   `SFCT_JIRA_GROUP=team-a` shows one, and `SFCT_JIRA_SPRINT=backlog` shows the tickets that are in no sprint instead of the active sprint.
   Those two are the default view.
   When the tracker advertises more than one group or sprint, the Start page shows a selector for each, remembers the choice for the session, and sends it with the list call, so switching teams or sprints needs no restart.
   A name the tracker did not advertise is refused, and a ticket that has a run stays listed with its run state whatever the view.
   The file does not change.
6. **Check before a live run.**
   - The label is on the tickets you want, and on no other: a listing with the label removed from the scope file is refused at start.
   - The JQL the service sends is the base AND the label AND the group AND the sprint AND the dispatch states, for example `(project = PROJ) AND labels = "aiatm-sandbox" AND ((cf[NNNNN] = "<team a id>") OR (cf[NNNNN] = "<team b id>")) AND (sprint in openSprints()) AND status in ("Selected for Development") ORDER BY key ASC`.
     Paste it into the JIRA search box: it must show the same tickets as the Start page.
   - Done, Rejected or any other non-dispatch ticket that carries the label is not on the Start page.
   - `SFCT_JIRA_DEMO_NO_LABEL` is not set. It is refused in the live profile, and real runs always filter by label.
   - A run reads the ticket and ends at the pull request, and the Tracker and MR strip says the tracker is read-only.
   - Nothing in JIRA changed: look at the ticket's history.
7. **Keep it read-only.**
   An `acli` login is not read-only (see "What read-only rests on" above), so the allowlist in `python/jira_tracker/acli.py` is the only thing that stops a write.
   Log in with a dedicated account that has only the Browse Projects permission on the project, so that JIRA itself refuses a write.
   The agent never moves a ticket: a person does, from the "Next in the tracker" line.
8. **Look at a board without a login, or without asking JIRA each time.**
   `cache_ttl_s` keeps what `acli` printed, and `source: cache` replays a snapshot you copied into the config directory (see "The read cache and the replay" above).
   A snapshot holds real ticket text, so keep it out of git.

The setup guide for the whole stack is [docs/guides/dev-env-setup.md](../../docs/guides/dev-env-setup.md).
