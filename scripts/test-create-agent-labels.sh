#!/usr/bin/env bash
# Intent (the dogfood pass, Build 4): create-agent-labels.sh creates the six agent:* labels a repo lacks and, run again, creates
# none and touches no label that exists, whatever its colour. A small server speaking the labels part of GitHub's API stands in
# for GitHub, so the test needs no account and writes nowhere real. Usage: scripts/test-create-agent-labels.sh
set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
server=""
trap '[ -z "$server" ] || kill "$server" 2>/dev/null; rm -rf "$work"' EXIT
fails=0
cat >"$work/server.py" <<'PY'
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

labels = {"bug": "d73a4a", "Agent:Done": "123456"}  # one unrelated, one that differs from ours only in case and colour
posts = []

class H(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path == "/_posts": return self._send(200, posts)
        if self.path.startswith("/repos/AndoNorth/agent-lab"):
            if self.headers.get("Authorization") != "Bearer file-token": return self._send(401, {})
            if "/labels" not in self.path: return self._send(200, {"has_issues": True})
            names = ["agent:ready", "agent:running", "agent:needs-input", "agent:in-review", "agent:done", "agent:failed"]
            return self._send(200, [{"name": n, "color": "000000"} for n in names] if self.path.endswith("page=1") else [])
        if self.path.startswith("/repos/o/r/labels"):
            page = int(self.path.split("page=")[-1]) if "page=" in self.path else 1
            return self._send(200, [{"name": n, "color": c} for n, c in labels.items()] if page == 1 else [])
        if self.path == "/repos/o/r": return self._send(200, {"has_issues": True})
        self._send(404, {})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body["name"].lower() in {n.lower() for n in labels}: return self._send(422, {"message": "already_exists"})
        labels[body["name"]] = body["color"]; posts.append(body); self._send(201, body)
    def log_message(self, *a): pass

s = HTTPServer(("127.0.0.1", 0), H)
print(s.server_address[1], flush=True)
s.serve_forever()
PY
python3 "$work/server.py" >"$work/port" &
server=$!
for _ in $(seq 50); do [ -s "$work/port" ] && break; sleep 0.1; done
port="$(cat "$work/port")"
run() { SFCT_GITHUB_REPO=o/r SFCT_GIT_TOKEN=test-token GITHUB_API_URL="http://127.0.0.1:$port" "$root/scripts/create-agent-labels.sh" "$@" 2>&1; }
check() { if [ "$2" = "$3" ]; then echo "PASS  $1"; else echo "FAIL  $1: wanted '$3', got '$2'"; fails=$((fails + 1)); fi; }

out="$(run --dry-run)"
check "a dry run names five missing labels and creates none" "$(curl -s "127.0.0.1:$port/_posts" | jq length) $(grep -c 'would create label' <<<"$out")" "0 5"
out="$(run)"
check "the first run creates the five labels it lacks" "$(curl -s "127.0.0.1:$port/_posts" | jq -r '[.[].name] | sort | join(",")')" "agent:failed,agent:in-review,agent:needs-input,agent:ready,agent:running"
check "the first run says so" "$(tail -1 <<<"$out")" "o/r: created 5 label(s), 1 already there"
out="$(run)"
check "a second run creates nothing" "$(tail -1 <<<"$out") $(curl -s "127.0.0.1:$port/_posts" | jq length)" "o/r: created 0 label(s), 6 already there 5"
# The documented command has no repo or token in its environment: it is the dogfood repo and the dogfood token file.
mkdir -p "$work/home/.config/agent-lab"
printf 'SFCT_GIT_TOKEN=file-token\n' >"$work/home/.config/agent-lab/dogfood.env"
chmod 600 "$work/home/.config/agent-lab/dogfood.env"
out="$(env -u SFCT_GITHUB_REPO -u SFCT_GIT_TOKEN HOME="$work/home" GITHUB_API_URL="http://127.0.0.1:$port" "$root/scripts/create-agent-labels.sh" --dry-run 2>&1)"
check "with nothing set it reads AndoNorth/agent-lab with the token in dogfood.env" "$(tail -1 <<<"$out")" "AndoNorth/agent-lab: would create 0 label(s), 6 already there"
# With no token in the environment and no dogfood.env, it must not fall back to the sandbox token of a stack .env.
mkdir -p "$work/empty"
out="$(env -u SFCT_GITHUB_REPO -u SFCT_GIT_TOKEN HOME="$work/empty" GITHUB_API_URL="http://127.0.0.1:$port" "$root/scripts/create-agent-labels.sh" --dry-run 2>&1)" && rc=0 || rc=$?
check "with no dogfood token it refuses, naming the file" "$rc $(grep -c 'no dogfood token' <<<"$out")" "1 1"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
