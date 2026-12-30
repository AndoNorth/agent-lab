# agent-lab's workspace layer

The factory's own files on top of [workspace-template/](../../workspace-template/README.md), so the factory can work on its own repo.
The template stays the shared core (agents, skills, the command guard, pipelines, `preflight.sh`).
This folder holds only what is this project's, and `scripts/build-workspace.sh` lays it over the template to make a deployed copy.

| File here | In the built copy |
| --------- | ----------------- |
| `repos/INDEX.md`, `repos/agent-lab.md` | replace the template's index; the card for this repo |
| `domains.yaml` | replaces the template's domains with the engine's areas |
| `targets.yaml` | new: the run target for this repo, with its `verify` commands (`SFCT_TARGETS_FILE`) |
| `.claude/hooks/local-patterns.txt` | new: extra denied commands |
| `.claude/hooks/local-cases.sh` | new: guard test cases, run by the template's `test-guard.sh` |
| `.claude/platform-preflight.sh` | new: checks uv, node, vp and docker |
| `settings.add.json` | merged into `.claude/settings.json`: its `permissions.allow` and `permissions.deny` entries join the template's as a sorted union |
| `AGENTS.append.md` | appended to `AGENTS.md` |

A file here with the same path as a template file replaces it.
Anything else in a deployed copy (run records, artifacts, worktrees) belongs to the copy and is never touched by a build.

Improve a generic rule in `workspace-template/`, so every deployment gets it.
Put a rule that names this repo here.
A lesson a factory run learns goes back as a pull request to one of the two.

```bash
scripts/build-workspace.sh ~/factory-workspace            # at HEAD
scripts/build-workspace.sh ~/factory-workspace <commit>   # at a pinned commit
```

To use a built copy, point `SFCT_HC_WORKSPACE` (the hc harness) and `SFCT_WORKSPACE_DIR` (the pipelines and worker mount) at it.
Set `SFCT_HC_WORKSPACE_SOURCE` to a checkout of this repo on the dispatch host, and the harness builds the copy at each run start and keeps each run on the build it started with ([platform-provisioning.md](../../docs/guides/platform-provisioning.md#building-the-workspace-at-run-start)).
Build, not symlink: the `hc` harness commits snapshots into the folder it points at, so a link into the repo would let a run see edits to the repo mid-run.
