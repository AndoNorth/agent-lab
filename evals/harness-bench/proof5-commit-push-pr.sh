#!/usr/bin/env bash
# Proof 5: the runner publishes the agent's edits (publish dir, no .git copied, hooks off, Job-Id trailer, push)
# and a PR is opened with the GitHub REST API. The real PR call needs the sandbox token, which is pending, so this
# only builds the hand-made payload and prints the curl that will be run once the token is in stacks/ticket-agent/.env.
# usage: proof5-commit-push-pr.sh <agent-workspace> <job-id> <title>
set -euo pipefail
source "$(dirname "$0")/lib.sh"
AGENT_WS="$1"; JOB_ID="$2"; TITLE="$3"
BRANCH="agent/$JOB_ID"
PUB="$DATA/publish-$JOB_ID"; rm -rf "$PUB"
G="git -c core.hooksPath=/dev/null -c user.name=agent-runner -c user.email=runner@example.invalid"
git clone -q "$DATA/origin.git" "$PUB"
cd "$PUB"
git checkout -q -b "$BRANCH"
# Mirror the workspace as regular files only: no .git, symlinks rejected, deletions mirrored.
if find "$AGENT_WS" -path "$AGENT_WS/.git" -prune -o -type l -print | grep -q .; then echo "symlink in workspace" >&2; exit 1; fi
rsync -a --delete --exclude=.git --exclude=__pycache__ --exclude=.pytest_cache "$AGENT_WS"/ "$PUB"/
git add -A
git diff --cached --quiet && { echo "no_changes"; exit 2; }
git diff --cached --numstat
$G commit -q -m "Implement ticket (agent)" -m "Job-Id: $JOB_ID"
git push -q origin "$BRANCH"
echo "pushed: $(git rev-parse HEAD) on $BRANCH; origin now has:"; git --git-dir="$DATA/origin.git" branch -v
cat <<PAYLOAD
--- PR payload (POST /repos/AndoNorth/ai-atm-sandbox/pulls), not sent: token pending
PAYLOAD
python3 - "$TITLE" "$BRANCH" "$(git rev-parse HEAD)" <<'PY'
import json,sys
title,branch,sha=sys.argv[1:4]
print(json.dumps({"title":title,"head":branch,"base":"main","body":f"Opened by the agent runner.\n\nJob-Id trailer is on commit {sha[:8]}.","draft":False},indent=2))
PY
echo 'curl -sS -X POST -H "Authorization: Bearer $AIATM_GIT_TOKEN" -H "Accept: application/vnd.github+json" https://api.github.com/repos/AndoNorth/ai-atm-sandbox/pulls -d @payload.json   # pending token'
