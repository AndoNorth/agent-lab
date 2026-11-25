# Connect: local Canvas dashboard → remote OpenHands, your own Claude token

Client-side half of [`setup-remote-oh.md`](./setup-remote-oh.md). You get a
dashboard on your own machine, driving a conversation whose actual execution
(files, terminal, Claude Code CLI) happens on the remote box — but
authenticated with *your* Claude subscription, scoped to *your* conversation
only.

Important: the Canvas UI's onboarding "Set up credentials" step saves to the
agent-server's **global** secret store — any conversation anyone starts on
that server could then use it. Skip that step. Use the API calls below
instead, which write to the conversation's own private registry.


## Quick reference (copy-paste, no agent needed)

Matches the numbered steps below — this is just the condensed command list:

```bash
# step 1: your own token, on your own machine, logged into your own claude.ai account
claude setup-token
# copy the printed token

# step 2: reach the remote agent-server + its session key
export OH_BACKEND=http://<remote-address>:18010
export OH_KEY="<session key, shared with you out of band>"

# step 3: create a conversation, then inject your token as a
# conversation-scoped secret — see step 3 below for the full commands,
# don't skip the "put the token in a file first" part

# step 4: clone the repo (only the frontend needs this — agent-server runs
# remotely) and open the dashboard
git clone https://github.com/OpenHands/OpenHands.git
cd OpenHands
npm install   # first time only
VITE_BACKEND_BASE_URL=$OH_BACKEND VITE_SESSION_API_KEY=$OH_KEY npm run dev:frontend
# -> http://localhost:3001

# step 5: when done, delete the conversation (see below) — this also
# deletes its scoped secret
```

The rest of this doc is the "why" (the onboarding gap, the Cloud-backend
trap) and the exact commands for step 3, which involve handling a secret
value carefully — worth reading once even if you copy-paste the block above.


## Never add a "Cloud" backend in this dashboard

Canvas can talk to more than one backend, switchable from **Manage Backends**
in the UI. Ours is a `local` backend — it only ever points at your own
`agent-server` via `VITE_BACKEND_BASE_URL`. OpenHands also sells a hosted
Cloud product (`app.all-hands.dev`), and Canvas has a built-in "Cloud"
backend option for it.

Traced this directly in the frontend source
(`src/api/secrets-service.ts`, `src/api/cloud/secrets-service.api.ts`,
`src/api/backend-registry/default-backend.ts`): when the active backend is
`kind: "cloud"`, every secret call — including the token itself, not just its
name — gets POSTed to `app.all-hands.dev` instead of your agent-server. It's
a legitimate feature of their commercial product, correctly gated behind an
explicit separate login (`manage-backends-modal.tsx`'s `handleCloudLogin`),
and **not** something our `local`-backend setup ever touches by default.

The only way this becomes a problem is a person, on this dashboard, going
into Manage Backends and adding/logging into a Cloud backend themselves —
at that point their token would go to OpenHands's own servers instead of
staying on your box. Nobody using this environment should ever need to do
that. **Don't add a Cloud backend here, and don't log into one from this
dashboard.** If Manage Backends ever shows anything other than your one
`local` backend pointed at your own `agent-server`, that's a sign someone
did this — check it, don't ignore it.


## The ACP-onboarding gap (read this before you click anything in the UI)

OpenHands has two separate places credentials can live:

- **Global secrets** (`PUT /api/settings/secrets`) — visible to *every*
  conversation any user starts on that agent-server from then on.
- **Conversation secrets** (`POST /api/conversations/{id}/secrets`) — visible
  only inside that one conversation, gone when it's deleted.

The Canvas onboarding modal's "Set up credentials" step — the normal,
click-through way anyone would expect to enter a Claude Code token — **only
ever writes to the global store.** This is confirmed straight from the
frontend source
(`src/hooks/use-save-acp-secrets.ts`: "*persists each filled field as a
global secret*"). There is currently no UI control that writes a
conversation-scoped secret instead. This isn't a config toggle you're missing
— the capability just isn't wired into the onboarding/Settings forms yet.

Practical consequence for a shared box: if anyone pastes their token into
that onboarding form, it becomes usable by anyone else who can reach the
agent-server and start a conversation — not because of a bug, just because
that's the only store the form writes to. On a single-trusted-operator box
this may be an acceptable risk you consciously accept; on anything with more
than one person who can reach the API, it defeats the "own subscription,
scoped usage" goal.

**What this means for each audience using these docs:**

- **Want real per-conversation isolation** → use the API calls in steps 1–5
  below (`StaticSecret` via the conversation secrets endpoint). Never touch
  the onboarding credentials step; leave it blank/skip it.
- **Want to just use the UI, no scripting, and accept the tradeoff** →
  paste the token into onboarding as normal. Understand it's then a
  de-facto shared credential on that server until you delete it via
  `DELETE /api/settings/secrets/{name}` — treat it the same as you'd treat a
  shared root password: fine for a solo box, not fine for a team box.
- **Want UI convenience *and* isolation** → someone runs the API calls once
  per conversation (the helper function at the bottom of this doc, or a
  small wrapper script/bookmarklet), *then* hands the resulting conversation
  URL to the person who wants to click around in Canvas from there. The API
  step is unavoidable today; only the follow-on interaction can be pure UI.

If a future OpenHands release adds a conversation-scoped option to the
onboarding form itself, this gap goes away — worth periodically checking
`use-save-acp-secrets.ts` / the onboarding step component if you're relying
on this long-term.


## 1. Get your own Claude Code OAuth token

Run this on **your own machine**, logged into **your own** claude.ai account
— not on the remote box, not on someone else's behalf:

```bash
claude setup-token
```

Opens a browser OAuth approval; paste the code back when prompted. Prints a
long-lived token. Copy it — you'll paste it once per conversation, not once
globally.

If someone else needs to use this environment, they run this same command
themselves, on their own machine. There's no way to mint a token for their
subscription without them doing this step.


## 2. Reach the remote agent-server

Two options, pick based on how the remote box is set up:

**If you're on the VPN whenever you use this** — connect directly, no tunnel:
```bash
export OH_BACKEND=http://<remote-vpn-ip>:18010
```
The VPN already restricts who's on the network; the session key (below) is
the second layer on top of that. This is the simpler path — don't add an SSH
tunnel on top of a VPN you already trust, it's redundant complexity.

**If there's no VPN, or you want SSH's own access control on top** — tunnel
instead, and use the loopback address everywhere below:
```bash
ssh -N -L 18010:127.0.0.1:18010 you@remote-host
export OH_BACKEND=http://127.0.0.1:18010
```
Leave the tunnel running for the session.

**`-N` prints nothing, ever — not on success, not while idle.** After the
password prompt, the terminal just sits there with no further output. This is
correct and means the tunnel is up; it is not stuck. **Verified live**: this
silence was twice mistaken for a hung/failed connection during setup, when
`curl`ing the forwarded port from another terminal showed it working the
whole time. Don't Ctrl+C it because nothing printed — test with `curl -s
http://127.0.0.1:18010/server_info -H "X-Session-API-Key: $OH_KEY"` from
another terminal instead of watching this one for output.

Either way, you'll also need the session key from remote setup step 3
(`LOCAL_BACKEND_API_KEY` / whatever's in `session.env`) — every request below
needs it as the `X-Session-API-Key` header.

```bash
export OH_KEY="<the session key, shared with you out of band>"
```


## 3. Start the conversation via API, with a conversation-scoped token

Don't use the onboarding UI for this part — do it via API so the token never
touches the global store.

First, create the conversation (no token involved yet, so this part's safe to
run however you like):

```bash
CID=$(curl -s -X POST $OH_BACKEND/api/conversations \
  -H "Content-Type: application/json" \
  -H "X-Session-API-Key: $OH_KEY" \
  -d '{
    "workspace": {"kind": "LocalWorkspace", "working_dir": "/home/oh-agent/.openhands/agent-canvas/workspaces/<project>"},
    "agent": {"kind": "ACPAgent", "acp_command": ["npx", "-y", "@agentclientprotocol/claude-agent-acp"]}
  }' | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")

echo "conversation: $CID"
```

Then inject the token. **Put it in a `chmod 600` file first, not directly in
a shell command** — anything on a command line ends up in shell history and
is visible to other processes on the same machine via `ps`. A shell variable
interpolated into `-d '...'` has the same problem:

```bash
# once, in your own shell, not committed anywhere:
echo -n "<your CLAUDE_CODE_OAUTH_TOKEN>" > /tmp/oh-token.txt
chmod 600 /tmp/oh-token.txt

python3 - "$CID" /tmp/oh-token.txt "$OH_BACKEND" "$OH_KEY" <<'PYEOF'
import json, sys, urllib.request

cid, tokfile, backend, key = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
with open(tokfile) as f:
    token = f.read().strip()

body = json.dumps({"secrets": {"CLAUDE_CODE_OAUTH_TOKEN": {"kind": "StaticSecret", "value": token}}}).encode()
req = urllib.request.Request(
    f"{backend}/api/conversations/{cid}/secrets",
    data=body, method="POST",
    headers={"Content-Type": "application/json", "X-Session-API-Key": key},
)
with urllib.request.urlopen(req, timeout=15) as resp:
    print(resp.status, resp.read().decode())
PYEOF

shred -u /tmp/oh-token.txt   # or `rm -f` if shred isn't available
```

This secret exists only inside conversation `$CID`. It's gone if the
conversation is deleted, and it was never written anywhere another
conversation could read it from. **Verified live**, not just by reading the
schema: run this exact flow against an agent-server whose `HOME` points at a
directory with no `.claude/.credentials.json` at all — no fallback login
possible — and a test message still gets answered correctly, proving the
token alone is what authenticated it.

**The file-first rule applies even when a script or agent is driving this for
you, not just when a human types at a terminal.** Passing the token *value*
as an argv to any wrapper — `python3 script.py "$TOKEN_VALUE"`, not just a
literal in `-d '...'` — puts it in `ps` output exactly the same way. Always
pass the file path as the argv and have the script open the file itself, as
shown above. This was gotten wrong once live during setup (a token value was
passed straight through as a python argv instead of a file path) — worth
rotating the token if that ever happens to you, and worth double-checking
`ps aux | grep <token>` on the box the moment you suspect it.


### Scripting a message instead of using the dashboard

If you want to drive the conversation entirely from the API rather than
opening Canvas, the message endpoint is `POST /api/conversations/{id}/events`
with this exact shape — `role`/`content`/`run`, not a generic event wrapper:

```bash
curl -s -X POST "$OH_BACKEND/api/conversations/$CID/events" \
  -H "Content-Type: application/json" \
  -H "X-Session-API-Key: $OH_KEY" \
  -d '{"role": "user", "content": [{"type": "text", "text": "your message here"}], "run": true}'
```

`"run": true` is required to actually kick off the agent turn — without it
the message is recorded but the agent stays idle. Poll
`GET /api/conversations/{id}` for `execution_status` (`idle` → `running` →
`finished`), then read the answer from
`GET /api/conversations/{id}/agent_final_response`.

If you're just using the Canvas dashboard, ignore this section — the UI
handles the correct shape for you. This is only for scripting/automation on
top of the API directly.


## 4. Point the local dashboard at the remote backend

Only the frontend needs to run on your machine — no need to run
agent-server locally too. If you already have an `OpenHands/OpenHands`
checkout for something else on this machine, **use that one** — check
`git remote -v` before cloning a second copy; a repo whose `origin` is
`https://github.com/OpenHands/OpenHands.git` already is this frontend, node
modules and all. Otherwise:

```bash
git clone https://github.com/OpenHands/OpenHands.git
cd OpenHands
npm install   # first time only
```

Then, from that checkout:

```bash
VITE_BACKEND_BASE_URL=$OH_BACKEND \
VITE_SESSION_API_KEY=$OH_KEY \
npm run dev:frontend
```

Opens on `http://localhost:3001`. The conversation you created in step 3
should already be listed — open it and drive it from there: message history,
workspace file browser, everything, same as the fully-local setup earlier.

> Don't touch **Manage Backends** beyond confirming it shows your one
> `local` backend. See "Never add a Cloud backend" above — adding one there
> is the one action in this whole flow that would send a token to OpenHands's
> own servers instead of staying on your box.

**Don't run other commands in the same terminal as `npm run dev:frontend`**
— it's a foreground process (it never returns a prompt), and Vite watches
the whole repo tree, so writing or running a script from inside that same
checkout triggers a full dev-server page reload, tearing down the
conversation's websocket. **Verified live**: repeated "page reload
debug_canvas.mjs" reloads, each one killing the event/bash websocket, were
traced to a debug script sitting in the watched repo root. Do scripting/API
work from a second terminal, and if you need scratch files, keep them
outside the checkout (or under `ops-docs/`, which Vite isn't configured to
watch for reloads the same way arbitrary repo-root files are).


## Known frontend issues (verified live against this exact setup)

**"Cannot find package" / `SyntaxError: ... does not provide an export
named 'DEFAULT_ENABLED_SKILL_NAMES'` / `Error: No result returned from
dataStrategy for route routes/index-home`, page won't load at all:**
stale `node_modules` — the checkout's `package.json` wants a newer
`@openhands/extensions` than what's actually installed. Check with:
```bash
grep '"@openhands/extensions"' package.json
grep '"version"' node_modules/@openhands/extensions/package.json
```
If they don't match, `npm ci` (not `npm install`) to force node_modules back
in sync with the lockfile, then restart `npm run dev:frontend`.

**Dashboard shows "Your LLM isn't set up yet, so conversations won't run" /
a persistent "Connecting" status on the conversation, even though the
conversation has a working ACP secret:** likely a false positive from
frontend/backend version skew, not a real block. Check the agent-server log
(`~/.openhands/agent-canvas/agent-server.log` on the remote box) for repeated
404s on `/api/llm/provider-connections`, `/api/automation/sdk-version`,
`/api/automation/health`, or `/api/canvas-extensions/installed` — those mean
this frontend checkout (tracking `main`) expects endpoints the pinned
`openhands-agent-server==1.38.0` doesn't have. **Verified live**: with this
banner showing, sending a message straight through the API (step 3's
`events` endpoint) still ran the real ACP Claude Code agent end-to-end and
returned a correct answer — the conversation works, the UI's readiness check
is just stale. Confirm via API before assuming the conversation is actually
broken; don't chase the banner by adding an LLM key you don't need for an
ACP agent.

**Quick smoke test:** [`debug_canvas.mjs`](./debug_canvas.mjs) is a small
Playwright script for exactly this kind of triage — point it at a URL, it
dumps console errors, failed responses, and a screenshot, and auto-dismisses
the first-run "Skip for now" wizard. Run it from the frontend checkout root
(so it resolves the local `playwright` dependency):
```bash
node ops-docs/debug_canvas.mjs "http://localhost:3001/conversations/$CID?backend=<backend-id>"
```
(`backend-id` comes from the URL Canvas itself puts in the address bar once
you've opened a conversation there.) Needs Chromium once:
`npx playwright install chromium`.


## 5. When you're done

```bash
curl -s -X DELETE "$OH_BACKEND/api/conversations/$CID" \
  -H "X-Session-API-Key: $OH_KEY"
```

Deletes the conversation and its secret registry with it — the token stops
being usable by anything on that server the moment this runs. Consider also
revoking the token from your claude.ai account settings if this was a
one-off/shared-trust session rather than your everyday machine.


## Helper script (optional)

If you do this often enough that the curl-then-python dance gets old, wrap
step 3 into one function. Still reads the token from a file, not an argument
— a function argument is just as visible in `ps` as a literal in the command:

```bash
start_remote_conversation() {
  local working_dir="$1"
  local tokfile="$2"   # path to a chmod-600 file containing the token
  local cid
  cid=$(curl -s -X POST "$OH_BACKEND/api/conversations" \
    -H "Content-Type: application/json" -H "X-Session-API-Key: $OH_KEY" \
    -d "{\"workspace\":{\"kind\":\"LocalWorkspace\",\"working_dir\":\"$working_dir\"},\"agent\":{\"kind\":\"ACPAgent\",\"acp_command\":[\"npx\",\"-y\",\"@agentclientprotocol/claude-agent-acp\"]}}" \
    | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
  python3 - "$cid" "$tokfile" "$OH_BACKEND" "$OH_KEY" <<'PYEOF'
import json, sys, urllib.request
cid, tokfile, backend, key = sys.argv[1:5]
with open(tokfile) as f:
    token = f.read().strip()
body = json.dumps({"secrets": {"CLAUDE_CODE_OAUTH_TOKEN": {"kind": "StaticSecret", "value": token}}}).encode()
req = urllib.request.Request(
    f"{backend}/api/conversations/{cid}/secrets", data=body, method="POST",
    headers={"Content-Type": "application/json", "X-Session-API-Key": key},
)
urllib.request.urlopen(req, timeout=15).read()
PYEOF
  echo "$cid"
}
```
