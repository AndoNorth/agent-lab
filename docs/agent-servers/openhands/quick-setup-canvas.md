# Quick setup: reconnect Canvas to ozzy2

Copy-paste checklist for redoing the client-side connection after a herdr
session reset or an ozzy2 reboot.
Full explanations live in
[`setup-remote-oh.md`](./setup-remote-oh.md) and
[`connect-to-remote-oh.md`](./connect-to-remote-oh.md) - read those once,
use this after.

Variables used below: `ando@ozzy2.campbellsci.com` (the remote box),
port `18010` (agent-server), port `3001` (Canvas frontend).


## 0. Check if agent-server is already running

```bash
ssh ando@ozzy2.campbellsci.com 'pgrep -af agent-server || echo NOT_RUNNING'
```
If it prints a PID, skip to step 2 - nothing on the server side needs
redoing.
If it says `NOT_RUNNING` (most likely cause: ozzy2 rebooted - this is a
`nohup` process, it does not survive a reboot), do step 1.


## 1. Restart agent-server (only if step 0 said NOT_RUNNING)

```bash
ssh ando@ozzy2.campbellsci.com '
  source $HOME/.local/bin/env
  cd ~
  LOCAL_BACKEND_API_KEY=$(cat ~/.openhands/agent-canvas/session.key)
  OH_SESSION_API_KEYS_0="$LOCAL_BACKEND_API_KEY" \
  nohup uv tool run --from openhands-agent-server==1.38.0 \
    --with openhands-sdk==1.38.0 --with openhands-tools==1.38.0 \
    --with openhands-workspace==1.38.0 \
    agent-server --host 127.0.0.1 --port 18010 \
    > ~/.openhands/agent-canvas/agent-server.log 2>&1 &
  disown
  echo PID:$!
'
```
Wait ~15s, then confirm:
```bash
ssh ando@ozzy2.campbellsci.com 'curl -s -m5 http://127.0.0.1:18010/server_info -H "X-Session-API-Key: $(cat ~/.openhands/agent-canvas/session.key)"'
```
Should return a JSON blob with `"title":"OpenHands Agent Server"`.

**If this keeps happening**, set it up as a systemd service instead (see
`setup-remote-oh.md` step 4's systemd subsection) so it survives reboots on
its own - worth doing once rather than repeating this step forever.


## 2. Open the SSH tunnel (client side, this machine)

In a dedicated terminal/pane, left running for the whole session:
```bash
ssh -N -L 18010:127.0.0.1:18010 ando@ozzy2.campbellsci.com
```
**This prints nothing on success, ever.** Don't Ctrl+C it because it looks
stuck - verify from a different terminal instead:
```bash
curl -s -m5 http://127.0.0.1:18010/server_info -o /dev/null -w "http_code:%{http_code}\n"
```
`http_code:200` means it's working. Anything else (`000`, `curl: (7)`)
means the tunnel isn't actually connected yet, or agent-server died again -
back to step 0.


## 3. Launch the Canvas frontend

In a second terminal/pane (not the tunnel's - that one must stay in the
foreground), from this repo's root:
```bash
ssh ando@ozzy2.campbellsci.com 'cat ~/.openhands/agent-canvas/session.key' > /tmp/ohkey.txt
export OH_KEY=$(cat /tmp/ohkey.txt); rm -f /tmp/ohkey.txt
VITE_BACKEND_BASE_URL=http://127.0.0.1:18010 VITE_SESSION_API_KEY=$OH_KEY npm run dev:frontend
```
Opens on `http://localhost:3001`. Your existing conversations should still
be listed - conversation persistence survives an agent-server restart (and
an ozzy2 reboot), only the running process doesn't.

Don't run other commands in this same terminal once `npm run dev:frontend`
is up - it's foreground-only, and Vite watches the whole repo tree, so
anything else written/run here triggers a disruptive full page reload.


## Using herdr for all of this

Do this whole checklist in **one herdr tab with multiple panes** - one pane
per long-running foreground process (the tunnel, the frontend), plus one
pane for one-shot remote checks/restarts. Don't share a pane between a
foreground process and a one-shot command, and don't spread this across
several tabs - it only needs one.

Create the tab and its panes up front:
```bash
herdr tab create --workspace "$HERDR_WORKSPACE_ID" --cwd "$HOME/workspace/automations/openhands-test" --label "canvas-setup" --no-focus
# -> returns tab_id and the first pane's pane_id; call it $P_CHECK

herdr pane split $P_CHECK --direction down --cwd "$HOME" --no-focus
# -> $P_TUNNEL

herdr pane split $P_TUNNEL --direction right --cwd "$HOME/workspace/automations/openhands-test" --no-focus
# -> $P_FRONTEND
```
Now run the checklist against those three panes instead of ad hoc
tabs/terminals:
- **`$P_CHECK`** - step 0 (status check) and step 1 (restart) one-shot
  commands.
- **`$P_TUNNEL`** - step 2's `ssh -N -L ...` tunnel, left running.
- **`$P_FRONTEND`** - step 3's `npm run dev:frontend`, left running.

Other herdr-specific gotchas:
- SSH here is password-only (no agent/key configured) - every `ssh`
  command needs the password typed interactively in that pane each time;
  herdr can't supply it for you. Send the command with `pane send-text` +
  `pane send-keys enter`, then ask for the password to be typed, then
  confirm with `pane wait-output` / `pane read`.
- A one-shot `ssh host 'command'` runs and returns to the local shell - it
  is not a persistent remote session. Re-prefix with `ssh host '...'` for
  every subsequent remote check in `$P_CHECK`; don't assume a prior remote
  command left you "logged in" to ozzy2 in that pane.
- `herdr pane wait-output <pane_id> --match TEXT` (or `--regex PATTERN`,
  mutually exclusive with `--match`) can false-match on the echoed command
  line itself if your target text also appears in the command you just
  sent - prefer a distinct one-off marker string, or just `pane read` after
  a short wait instead.
