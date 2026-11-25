# Setup: OpenHands agent-server on the remote dev box

Runs the OpenHands `agent-server` on a shared remote machine (e.g. the 96-core
Tilt host, or a WSL2 box), next to the repo checkout it operates on.
This is the only component that needs to live remotely — the ACP subprocess
(Claude Code CLI) is spawned by agent-server itself, on this same machine, so
this is where "the agent" actually executes. See ["How the agent actually
executes"](#how-the-agent-actually-executes) below for exactly what that
means.

No Docker involved here.
No Node/OpenHands repo clone needed either — agent-server ships as a PyPI
package pulled on demand by `uvx`. (The repo clone happens client-side, for
the dashboard — see [`connect-to-remote-oh.md`](./connect-to-remote-oh.md).)


## Quick reference (copy-paste, no agent needed)

The exact sequence, for a bare Linux box on a VPN/reachable via SSH tunnel:

```bash
# prerequisites
curl -LsSf https://astral.sh/uv/install.sh | sh
node --version   # confirm >= 22; install via distro package or nvm if not

# state dirs
mkdir -p ~/.openhands/agent-canvas/{dev_conversations,workspaces,bash_events,storage}

# session key
export LOCAL_BACKEND_API_KEY=$(openssl rand -base64 32)
echo "$LOCAL_BACKEND_API_KEY" > ~/.openhands/agent-canvas/session.key
echo "OH_SESSION_API_KEYS_0=$LOCAL_BACKEND_API_KEY" > ~/.openhands/agent-canvas/session.env
chmod 600 ~/.openhands/agent-canvas/session.key ~/.openhands/agent-canvas/session.env
echo "SHARE THIS KEY OUT OF BAND: $LOCAL_BACKEND_API_KEY"

# run it (foreground, for a first test)
OH_SESSION_API_KEYS_0="$LOCAL_BACKEND_API_KEY" \
uvx --from openhands-agent-server==1.38.0 \
  --with openhands-sdk==1.38.0 --with openhands-tools==1.38.0 \
  --with openhands-workspace==1.38.0 \
  agent-server --host 127.0.0.1 --port 18010

# from another terminal, confirm it's up:
curl -s http://127.0.0.1:18010/server_info \
  -H "X-Session-API-Key: $(cat ~/.openhands/agent-canvas/session.key)"
```

If this is a **WSL2 box** instead, the one thing that changes is the bind
address and how you expose the port — see
[the WSL2 section](#running-this-under-wsl2) below before you pick
`--host`. Everything else above is identical.

The rest of this doc is the "why" and the edge cases (systemd, WSL2,
security model, what the agent can actually touch). Read it once; the block
above is what you'll actually type.


## 1. Prerequisites

```bash
# Python + uv (agent-server runtime)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Node + npx (needed to spawn the Claude Code ACP subprocess:
# npx -y @agentclientprotocol/claude-agent-acp)
# Use your distro's Node 22.x package, or nvm.
node --version   # confirm >= 22
npx --version
```

Optional but recommended: do this as a **dedicated OS user** (e.g.
`oh-agent`) rather than your personal login — keeps the agent's filesystem
access and any future host-level credentials scoped away from your own
account. **Skippable for a solo/test setup** (which is what we actually ran
during development of this doc — same login as everything else on the box).
Worth doing for real once this is shared or long-lived, since — see
["What the agent can actually do"](#what-the-agent-can-actually-do-blast-radius)
below — it runs with the full filesystem/shell access of whichever OS user
started it.


## 2. Prepare state directories

```bash
mkdir -p ~/.openhands/agent-canvas/{dev_conversations,workspaces,bash_events,storage}
```

`workspaces/` is where you'll check out the Tilt-managed repo (or point
`working_dir` at wherever Tilt already expects it to live).


## 3. Generate a session API key

This gates every API call — without it, anyone who can reach the port can
list/create conversations and read the repo through the terminal tool.

```bash
export LOCAL_BACKEND_API_KEY=$(openssl rand -base64 32)
echo "$LOCAL_BACKEND_API_KEY" > ~/.openhands/agent-canvas/session.key
echo "OH_SESSION_API_KEYS_0=$LOCAL_BACKEND_API_KEY" > ~/.openhands/agent-canvas/session.env
chmod 600 ~/.openhands/agent-canvas/session.key ~/.openhands/agent-canvas/session.env
```

Two files, same value: `session.key` is the raw key (used by the manual
curl/foreground run below and by anyone reading it to hand out
out-of-band); `session.env` is the same value pre-formatted for systemd's
`EnvironmentFile=` in step 4's systemd subsection. Regenerate both together
when rotating — don't let them drift apart.

Share this key out-of-band (password manager, not Slack) with whoever should
be able to connect. Rotate it by regenerating and restarting agent-server.


## 4. Run agent-server

```bash
OH_SESSION_API_KEYS_0="$LOCAL_BACKEND_API_KEY" \
uvx --from openhands-agent-server==1.38.0 \
  --with openhands-sdk==1.38.0 \
  --with openhands-tools==1.38.0 \
  --with openhands-workspace==1.38.0 \
  agent-server --host 127.0.0.1 --port 18010
```

`uvx --from X ...` and `uv tool run --from X ...` are the same thing —
`uvx` is just uv's built-in alias for `uv tool run`. **Verified live**: the
actual remote setup this doc is based on used `uv tool run` form; either
works identically.

**The `--host` value is not one-size-fits-all — it depends on how you're
exposing this to remote users, covered in the networking section right
below.** `127.0.0.1` is correct for SSH-tunnel/VPN access; a WSL2 +
Windows-portproxy setup needs `0.0.0.0` instead, since portproxy has nothing
to forward to on a loopback-only bind. Don't copy `--host 127.0.0.1` blindly
— pick it based on which networking option you're actually using.

Also confirmed via `agent-server --help`: agent-server's *default* bind
flips from `127.0.0.1` to `0.0.0.0` automatically the moment
`OH_SESSION_API_KEYS_0` is set — so an explicit `--host` always overrides
that default, whichever way you're going.

### Quick foreground/background test run (no systemd)

For a first test, or while you're iterating on the bind address/flags,
skip systemd entirely — this is the actual flow used while developing this
doc:

```bash
OH_SESSION_API_KEYS_0="$LOCAL_BACKEND_API_KEY" \
nohup uvx --from openhands-agent-server==1.38.0 \
  --with openhands-sdk==1.38.0 --with openhands-tools==1.38.0 \
  --with openhands-workspace==1.38.0 \
  agent-server --host 0.0.0.0 --port 18010 \
  > ~/.openhands/agent-canvas/agent-server.log 2>&1 &
disown
echo "PID: $!"
```

Check it's alive: `curl -s http://127.0.0.1:18010/server_info -H "X-Session-API-Key: $LOCAL_BACKEND_API_KEY"`.
Tail the log: `tail -f ~/.openhands/agent-canvas/agent-server.log`.
To restart with different flags: `kill <PID>` (from the `echo` above, or
`pgrep -f agent-server`), then re-run the command with whatever changed.
This is fine for a single-user/test box; move to systemd (below) once it
needs to survive reboots or run unattended for real.

### As a systemd service (for anything longer-lived or shared)

`/etc/systemd/system/oh-agent-server.service`:

```ini
[Unit]
Description=OpenHands agent-server
After=network.target

[Service]
User=oh-agent
EnvironmentFile=/home/oh-agent/.openhands/agent-canvas/session.env
ExecStart=/home/oh-agent/.local/bin/uvx --from openhands-agent-server==1.38.0 \
  --with openhands-sdk==1.38.0 --with openhands-tools==1.38.0 \
  --with openhands-workspace==1.38.0 agent-server --host 127.0.0.1 --port 18010
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

(Swap `--host 127.0.0.1` for `0.0.0.0` here too if you're on the WSL2 +
portproxy path instead of SSH/VPN — same rule as step 4 above.)

Confirmed via `agent-server --help`: the only env var is `OH_SESSION_API_KEYS_0`
(inline value — there's no `_FILE` variant). systemd's own `EnvironmentFile=`
does the file-to-env-var job instead, so `session.env` should contain:

```
OH_SESSION_API_KEYS_0=<your generated key>
```

```bash
chmod 600 /home/oh-agent/.openhands/agent-canvas/session.env
sudo systemctl daemon-reload
sudo systemctl enable --now oh-agent-server
```

> Note: systemd units generally assume a native Linux init system. On WSL2,
> systemd support depends on your distro/WSL version (`systemctl` needs
> `[boot] systemd=true` in `/etc/wsl.conf`, WSL restarted). If that's not set
> up, use the nohup/background approach above instead — simpler, and what
> we actually used on the WSL2 box this was tested against.


## 5. Networking — get this reachable without exposing it publicly

agent-server bound to `127.0.0.1` is reachable only on the box itself.
Pick the option that matches your actual setup:

**Option A — SSH tunnel (simplest, no extra infra, bare Linux/Mac box):**
Each user runs, from their own machine:
```bash
ssh -N -L 18010:127.0.0.1:18010 you@remote-host
```
Then their local Canvas frontend points at `http://127.0.0.1:18010` as if it
were local. Access control = your existing SSH/key setup. Bind agent-server
to `127.0.0.1` for this option — no reason to expose it further.

**Option B — already on the same VPN/LAN as your users:**
Bind agent-server to `127.0.0.1` still (nothing needs it exposed further)
and have users connect straight to whatever address reaches the box on that
network — a VPN already restricts who's on it, so the session key is your
second layer, not your only one.

**Option C — WSL2 box, reached from outside the WSL VM (covers the actual
box this was tested against):** see the next section — this is different
enough from A/B that it gets its own walkthrough, and it's the one case
where you *do* need `--host 0.0.0.0`.

**Option D — reverse proxy with TLS + its own auth (more than a couple
people need routine access):**
Put nginx/Caddy in front, terminate TLS, optionally add basic auth or an
allowlist on top of the session key. More setup, worth it only past "a
handful of trusted people over SSH/VPN."

Whichever option: never bind agent-server directly to a public interface
without at minimum the session key set — the API has no other auth by
default and no per-user accounts/RBAC. It isolates by conversation ID, not
by identity.


## Running this under WSL2

This section didn't exist in the first draft of this doc — it came out of
actually setting this up against a real WSL2 box, which behaves
meaningfully differently from a bare Linux host. If your remote box is a
plain Linux server or VM, skip this section entirely.

The core issue: WSL2 runs its own lightweight VM with its own network
namespace. A service bound to `127.0.0.1` *inside* WSL2 is not reachable
from the Windows host's LAN IP, let alone from another machine — Windows
and WSL2 are, networking-wise, two separate boxes that happen to share
hardware. You need one of:

**Option 1 — mirrored networking (simpler, needs Windows 11 22H2+ and a
WSL2 version that supports it):**

In Windows, edit `%UserProfile%\.wslconfig`:
```ini
[wsl2]
networkingMode=mirrored
```
Then from PowerShell: `wsl --shutdown`, reopen your WSL terminal. WSL2 now
shares the Windows host's network interface directly — a service bound to
`127.0.0.1:18010` inside WSL becomes reachable at the Windows host's own
LAN IP, same port, no further steps. Check `wsl --version` first to confirm
your kernel supports it.

**Option 2 — classic port proxy (works on any WSL2 version):**

1. Bind agent-server to `0.0.0.0`, not `127.0.0.1` — a portproxy has
   nothing to forward to on a loopback-only bind:
   ```bash
   agent-server --host 0.0.0.0 --port 18010
   ```
2. Get the WSL2 VM's internal IP, from inside WSL:
   ```bash
   hostname -I | awk '{print $1}'
   ```
3. In **Windows PowerShell, as Administrator**:
   ```powershell
   netsh interface portproxy add v4tov4 listenport=18010 listenaddress=0.0.0.0 connectport=18010 connectaddress=<WSL_IP_from_step_2>
   New-NetFirewallRule -DisplayName "OpenHands agent-server" -Direction Inbound -LocalPort 18010 -Protocol TCP -Action Allow
   ```

**The catch with Option 2, and the reason it's called out explicitly:** the
WSL2 VM's internal IP **changes on every WSL restart** unless you're on
mirrored mode or have pinned it some other way. The portproxy rule silently
goes stale after any restart/reboot — `netsh interface portproxy show
v4tov4` to check the current mapping, and re-run the `netsh ... add`
command with the new IP when it drifts. If you're rebooting/restarting
WSL often, mirrored mode (Option 1) avoids this entirely and is worth the
Windows-version check.

**Your access control here is the session key plus the Windows Firewall
rule** — not SSH/VPN, since the whole point of the portproxy is to make the
port reachable from outside without an SSH hop. Keep the firewall rule
scoped (specific source IPs/subnet, not "Any") if your network allows it,
rather than relying on the session key alone.


## What the agent can actually do (blast radius)

Worth stating plainly, since everything else in this doc is careful about
*credential* scoping but that's a different question from *filesystem*
scoping: the `terminal`, `file_editor`, `read_file`, and `write_file` tools
(and, for ACP agents, the real Claude Code CLI's own `Bash`/`Read`/`Write`/
`Edit` tools — see the execution-model section below) run **unsandboxed, as
whichever OS user started agent-server.** This is not confined to
`working_dir`. A conversation's terminal tool can `cd` anywhere that OS user
can, read anything that user can read, and run anything that user's shell
can run — this came directly from the `usable_tools` list agent-server
reports at `/server_info`, not from anywhere in the official docs.

Practical consequence: whoever can create a conversation on this
agent-server has, for the duration of that conversation, the same
filesystem/shell reach as the OS account running it. This is exactly why
step 1's "dedicated OS user" recommendation exists — it bounds that blast
radius to whatever that dedicated account can touch, rather than your own
personal login. For a solo/test box this is an acceptable, known tradeoff;
for anything shared, treat "who can reach the agent-server API" as
equivalent to "who has a shell as this OS user," because functionally, they
do.


## How the agent actually executes

When the agent is an ACP agent (Claude Code, as in this whole setup — not
OpenHands's own native agent), here's the actual process chain, confirmed by
inspecting the running processes on a live box:

```
agent-server                         (this process, Python, uvx-installed)
  → npx -y @agentclientprotocol/claude-agent-acp
      (JS wrapper: receives CLAUDE_CODE_OAUTH_TOKEN, speaks ACP/JSON-RPC
       to agent-server over stdio)
    → claude                          (the real Claude Code CLI binary,
                                        @anthropic-ai/claude-agent-sdk)
        --output-format stream-json --input-format stream-json
        --permission-prompt-tool stdio
        --tools default
        --setting-sources=user,project,local
        --disallowedTools AskUserQuestion
        --allow-dangerously-skip-permissions
```

A few things worth knowing that follow directly from those flags:

- **`--tools default`** — this is genuinely the same Claude Code CLI
  toolset you'd get running `claude` yourself on this box (Bash, Read,
  Write, Edit, Glob, Grep, WebFetch, etc). agent-server is not substituting
  its own tool implementations for ACP agents; it's a process manager and
  message relay. (Its own `/server_info` lists a different tool list —
  `file_editor`, `task_tracker`, `terminal`, etc — that's for OpenHands's
  *native* agent kind, and doesn't apply when `agent_kind` is `ACPAgent`.)
- **`--setting-sources=user,project,local`** — it reads the *same*
  `~/.claude` config as a normal login on this machine: `CLAUDE.md`,
  skills, hooks, everything. If the OS user running agent-server has
  personal Claude Code customizations, every ACP conversation on this box
  inherits them. Worth knowing if responses come back oddly
  personalized/styled — that's why, not a bug.
- **`--allow-dangerously-skip-permissions` + `--permission-prompt-tool
  stdio`** — Claude Code's own interactive permission prompts are bypassed;
  OpenHands's `confirmation_policy` (defaults to `"NeverConfirm"` on a
  conversation) is what actually gates tool execution instead, routed back
  through the ACP JSON-RPC channel.
- **`--disallowedTools AskUserQuestion`** — disabled because there's no
  human in the loop on the ACP side to answer it; OpenHands drives
  conversations headlessly.


## Cloud backend — the other place secrets can leave the box

Everything above secures reaching *this* agent-server. There's a separate
risk on the client side worth knowing about before you hand this out: Canvas
(the dashboard people use to connect) supports a built-in "Cloud" backend
pointed at OpenHands's own hosted product (`app.all-hands.dev`). Traced in
the frontend source — when a user's active backend is `kind: "cloud"`,
secret values get POSTed there instead of to your `agent-server`.

Our whole setup here always seeds a `local` backend pointed at your
`agent-server` — this only becomes a problem if someone, in Canvas's Manage
Backends screen, manually adds/logs into a Cloud backend themselves. Nobody
using this environment needs to do that. Tell whoever you hand this to:
don't touch Manage Backends beyond confirming it shows your one `local`
backend. Full detail in "Never add a Cloud backend" in
[`connect-to-remote-oh.md`](./connect-to-remote-oh.md).


## Repo / Tilt workspace layout

Point conversation `working_dir` at the checkout Tilt watches, e.g.:

```
~/.openhands/agent-canvas/workspaces/<project>/
```

Single active user today, but if this ever goes multi-user: give each
conversation its own `git worktree` under that path rather than sharing one
checkout — two conversations `git checkout`-ing the same directory will
stomp each other, and Tilt would need to watch/build each worktree
independently (separate namespaces or Tilt resource sets) for concurrent
hot-reload to actually work.


## Confirm it's up

```bash
curl -s http://127.0.0.1:18010/server_info \
  -H "X-Session-API-Key: $(cat ~/.openhands/agent-canvas/session.key)"
```

(Use the box's own reachable address instead of `127.0.0.1` if you're
testing from outside — e.g. the Windows host's LAN IP for a WSL2 box.)

Should return a JSON blob with `"title":"OpenHands Agent Server"`.

Next: [`connect-to-remote-oh.md`](./connect-to-remote-oh.md) for the client
side — local dashboard + your own Claude Code token, scoped per-conversation.

> **Before you tell people to just log in and click through onboarding:**
> Canvas's onboarding credentials form only ever writes to the *global*
> secret store on this server — not scoped to their conversation. On a
> shared box, that means one person's pasted token becomes usable by
> anyone else who can reach this agent-server. See "The ACP-onboarding gap"
> in `connect-to-remote-oh.md` for what to tell users instead.
