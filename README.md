# Software Factory

Pick a ticket. An agent plans it, asks you what it needs, and opens the merge request.

<p align="center">
  <a href="https://github.com/AndoNorth/ai-atm-n8n/actions/workflows/ci.yml"><img alt="ci" src="https://github.com/AndoNorth/ai-atm-n8n/actions/workflows/ci.yml/badge.svg?branch=main"></a>
</p>

The software factory runs coding agents as durable, reviewable runs.
A ticket from Jira or GitHub goes through a pipeline of steps on Temporal, with n8n as the tracker and code host layer.
A person answers the agent's questions and approves the plan and the merge request.
The factory and the AI workspace it dispatches agents into are deployed together to one machine.

![System context](docs/architecture/01-system-context.drawio.svg)

Solid boxes are built and dashed ones are planned.
The pipeline and the agent definitions are meant to come from the AI workspace, with a default pipeline provisioned.
Today the step order is fixed in the workflow, see [issue 73](https://github.com/AndoNorth/ai-atm-n8n/issues/73).

## Getting started

See [docs/repo-setup.md](docs/repo-setup.md) for one-time setup and [docs/dev-env-setup.md](docs/dev-env-setup.md) to bring the stacks up.
`./scripts/stack.sh mock up` runs the whole system with no network and no GPU, and [docs/demo-script.md](docs/demo-script.md) walks through a run.

Agents working in this repo start from [AGENTS.md](AGENTS.md).
