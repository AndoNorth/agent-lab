# Software Factory

Pick a ticket. An agent plans it, asks you what it needs, and opens the merge request.

<p align="center">
  <a href="https://github.com/AndoNorth/ai-atm-n8n/actions/workflows/ci.yml"><img alt="ci" src="https://github.com/AndoNorth/ai-atm-n8n/actions/workflows/ci.yml/badge.svg?branch=main"></a>
</p>

The software factory runs coding agents as durable, reviewable runs.
A ticket from Jira or GitHub goes through a pipeline of steps on Temporal, with n8n as the tracker and code host layer.
A person answers the agent's questions and approves the plan and the merge request.
The factory and the AI workspace it dispatches agents into are deployed together to one machine.

![System context](docs/diagrams/01-system-context.drawio.svg)

The pipeline and the agent definitions come from the AI workspace, with a default pipeline provisioned.

## Getting started

1. **See it run.**
   `./scripts/stack.sh mock up` runs the whole system with no network and no GPU, and [docs/guides/demo-script.md](docs/guides/demo-script.md) walks through a run.
2. **Set up your own environment.**
   [docs/guides/repo-setup.md](docs/guides/repo-setup.md) covers the one-time setup and [docs/guides/dev-env-setup.md](docs/guides/dev-env-setup.md) brings the stacks up against your tracker and code host.
3. **Deploy an AI workspace for your repo.**
   The factory dispatches agents into an AI workspace, so you need one that supports the agent workflow for your specific repo: its agents, instructions, skills and pipeline.
   Start from [workspace-template/](workspace-template/): copy it, describe your repos in `repos/`, and add your own agents and pipelines.
   Deploy the copy to the same machine as the factory.

Agents working in this repo start from [AGENTS.md](AGENTS.md).
