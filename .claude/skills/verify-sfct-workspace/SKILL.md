---
name: verify-sfct-workspace
description: Prove the AI workspace template in workspace-template/, and a deployed copy built with a layer from workspaces/, is well formed - required files, agent frontmatter, pipelines that use known step types and existing agents, no lab-specific paths, and a preflight that passes in a fresh copy. Use after changing workspace-template/, the Step enum, or a pipeline file. Needs no stack. Wraps scripts/check-workspace-template.sh. Needs verify-sfct-shared.
---

# verify-sfct-workspace

The workspace template is what the factory dispatches agents into, so a broken template breaks every run.
Read [verify-sfct-shared](../verify-sfct-shared/SKILL.md) first.

## When to use

- You changed anything under `workspace-template/` or `workspaces/`, or `scripts/build-workspace.sh`.
- You added a step type to the `Step` enum or a field to a pipeline file.
- You derived a workspace for a real environment from the template and want to check it still conforms (pass its directory as an argument).

## Run

```bash
.claude/skills/verify-sfct-shared/scripts/run.sh workspace                   # the template in this repository
.claude/skills/verify-sfct-shared/scripts/run.sh workspace script -- DIR     # another workspace directory
```

It takes a few seconds and starts nothing.

The software-factory layer is covered by building a copy and checking that:

```bash
scripts/build-workspace.sh /tmp/deployed && .claude/skills/verify-sfct-shared/scripts/run.sh workspace script -- /tmp/deployed
/tmp/deployed/.claude/hooks/test-guard.sh && scripts/test-build-workspace.sh
```

## What it covers

- Every required file exists and `preflight.sh` is executable.
- Each agent file has frontmatter with its own name and a description.
- Each pipeline has a unique id, a `default` pipeline exists, every step type is in the `Step` enum (or `validate`), and every named agent exists.
- The template holds no lab paths or host names, so it stays generic.
- `preflight.sh` passes in a fresh git copy.
