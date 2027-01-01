#!/usr/bin/env bash
# Intent (the dogfood pass, Build 3): the doctor says before any stack starts whether a dogfood pass can run: a token that writes
# and reads Actions, all six agent:* labels, a targets file for this repo only, and an issue that is open, agent:ready alone, written
# by someone who may write to the repo, and has an Acceptance criteria heading. A small server speaking those parts of GitHub's API
# stands in for GitHub, and its answers are changed per case. Usage: scripts/test-doctor-dogfood.sh
set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
server=""
trap '[ -z "$server" ] || kill "$server" 2>/dev/null; rm -rf "$work"' EXIT
fails=0
cat >"$work/server.py" <<'PY'
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

state_file = sys.argv[1]

class H(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        st = json.load(open(state_file))
        path = self.path.split("?")[0]
        if path == "/repos/o/r": return self._send(200, {"has_issues": True, "permissions": {"push": st["push"]}})
        if path == "/repos/o/r/actions/runs": return self._send(st["actions"], {"workflow_runs": []})
        if path == "/repos/o/r/labels": return self._send(200, [{"name": n} for n in st["labels"]] if self.path.endswith("&page=1") else [])
        if path == "/repos/o/r/issues/7":
            return self._send(200, {"state": "open", "user": {"login": "someone"}, "body": st["body"], "labels": [{"name": n} for n in st["issue_labels"]]})
        if path == "/repos/o/r/collaborators/someone/permission": return self._send(200, {"permission": st["permission"]})
        self._send(404, {})
    def log_message(self, *a): pass

s = HTTPServer(("127.0.0.1", 0), H)
print(s.server_address[1], flush=True)
s.serve_forever()
PY
printf 'targets:\n  - id: a\n    project: o/r\n' >"$work/ok.yaml"
printf 'targets:\n  - id: a\n    project: o/other\n' >"$work/other.yaml"
python3 "$work/server.py" "$work/state.json" >"$work/port" &
server=$!
for _ in $(seq 50); do [ -s "$work/port" ] && break; sleep 0.1; done
port="$(cat "$work/port")"
good='{"push": true, "actions": 200, "labels": ["agent:ready","agent:running","agent:needs-input","agent:in-review","agent:done","agent:failed"], "issue_labels": ["agent:ready","size:S"], "permission": "write", "body": "Fix it.\n\n## Acceptance criteria\n- a\n"}'
run() { # <state json> [targets file]
  printf '%s' "$1" >"$work/state.json"
  SFCT_GITHUB_REPO=o/r SFCT_GIT_TOKEN=test-token GITHUB_API_URL="http://127.0.0.1:$port" "$root/scripts/doctor-dogfood.sh" --ticket 7 --targets-file "${2:-$work/ok.yaml}" 2>&1
}
case_() { # <name> <state json> <wanted text> [targets file]
  local out rc=0
  out="$(run "$2" "${4:-}")" || rc=$?
  local want_rc=1
  [ "$3" != "doctor: a dogfood pass can run on o/r" ] || want_rc=0
  if grep -qF -- "$3" <<<"$out" && [ "$rc" = "$want_rc" ]; then echo "PASS  $1"
  else echo "FAIL  $1 (exit $rc)"; sed 's/^/      | /' <<<"$out" | head -12; fails=$((fails + 1)); fi
}
mod() { jq -c "$1" <<<"$good"; }
case_ "a repo, labels, token and issue that are all right pass" "$good" "doctor: a dogfood pass can run on o/r"
case_ "a missing label is named" "$(mod '.labels -= ["agent:failed"]')" "labels missing: agent:failed"
case_ "a token that cannot write is refused" "$(mod '.push = false')" "the token may not write to o/r"
case_ "a token that cannot read Actions runs is refused" "$(mod '.actions = 403')" "cannot read Actions runs (HTTP 403)"
case_ "an issue with another agent label is refused" "$(mod '.issue_labels = ["agent:ready","agent:failed"]')" "carries agent labels 'agent:ready,agent:failed'"
case_ "an issue by someone who cannot write is refused" "$(mod '.permission = "read"')" "the author of #7 cannot write to o/r"
case_ "an issue with no Acceptance criteria heading is refused" "$(mod '.body = "Fix it."')" "has no Acceptance criteria heading"
case_ "a targets file naming another repo is refused" "$good" "names o/other, not o/r" "$work/other.yaml"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
