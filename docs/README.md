# Documentation

Start at the top and stop when you have what you need.
Each level goes deeper and links to the next, and a fact lives on one page that the others link to.

| Level | Read | For |
| ----- | ---- | --- |
| 0 | [README.md](../README.md) | What the factory is, with one diagram |
| 1 | [ARCHITECTURE.md](../ARCHITECTURE.md) | The conceptual system, the short-term target and the long-term goal |
| 2 | The `README.md` in a component's directory | What that component is, its contract, and how to verify it |
| 3 | [system-design/](system-design/) | Feature designs: one page per capability, with its status |
| 4 | [guides/](guides/) | How to set up, run, check and extend the repo |

[glossary.md](glossary.md) defines the project's own terms, so use it when a word could mean more than one thing.
[diagrams/](diagrams/) holds the draw.io sources and exports that the pages above embed.
[system-design/software-factory-alignment/](system-design/software-factory-alignment/README.md) holds the alignment report between this factory and two reference kits, with the handoff note.
[scripts/README.md](../scripts/README.md) catalogues the scripts, and lives with them.

## Component READMEs

A component is a directory with a job of its own, such as `python/agent_runner/`, `python/jira_tracker/`, `scripts/`, `web/` or `workspace-template/`.
Its `README.md` is the overview of that directory and holds:

- **Intent**: what the component is for, in a few lines.
- **Contract**: what it accepts and returns, or what other parts rely on.
- **Backends or variants**: what can be switched, and how (for example which tracker serves a run).
- **Verify**: the script or test that proves it still holds.

A README links to the feature designs that change the component and to the guide that sets it up.
It does not repeat them.
Whether a separate component page under `system-design/` is ever needed is left open until a component README proves too small.
