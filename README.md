# agent-lab

agent-lab is a shared engine that people use together, that improves its own AI workspace, and that will build itself.

<p align="center">
  <a href="https://github.com/AndoNorth/agent-lab/actions/workflows/ci.yml"><img alt="ci" src="https://github.com/AndoNorth/agent-lab/actions/workflows/ci.yml/badge.svg?branch=main"></a>
</p>

agent-lab runs coding agents as durable, reviewable runs.
It began as a proof of concept that took one ticket to one merge request.
It is becoming a multiplayer engine: several people share one deployment, see the same runs and a board of work, and answer the agent's questions and approve at gates together.
Until sign-in is built, anyone who can reach the web app can start, approve and cancel runs, so run it only where you trust everyone who can reach it.
A ticket from GitHub, Jira or a file goes through a pipeline of steps on Temporal, with n8n as the tracker and code host layer, and GitHub issues and GitHub are the default.

The direction has four parts, described in [docs/system-design/direction.md](docs/system-design/direction.md). They are planned, and none of them is built unless this page says so:

- **Operations.** The web app will show a board of work, the runs, the resources they use and the flow between steps.
- **Self-improvement.** The same web app will show the AI workspace's tools, pipelines and state. Lessons and suggestions from runs will come back as pull requests on the workspace.
- **Metrics.** Each run will be tagged when it is dispatched, so the factory's share of the machine and of the model allowance can be told apart from everything else on it.
- **Releases.** Built: the engine has one version from its git tags, release notes made from pull request titles, and a Release workflow a person starts ([docs/guides/releases.md](docs/guides/releases.md)).

The factory and the AI workspace it dispatches agents into are deployed together to one machine.
The workspace is [workspace-template/](workspace-template/), which you copy and fill in, as the steps below say, plus an optional project layer.
This repo's own layer is [workspaces/agent-lab/](workspaces/agent-lab/README.md), and `scripts/build-workspace.sh` builds a deployed copy from the template and a layer, so this repo can dogfood itself before it builds itself.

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
