#!/usr/bin/env bash
# A Bash command of a real Claude Code session on the stand-in runs the repo's tests and cannot read the run token, with
# no account and no Claude token, on a stand-in that runs the runner image's own claude (launch.sh --dispatch --real-claude):
#   - scripted-api.py on the stand-in plays the model: one Bash call, the test command the session's prompt names, then
#     one Write of a new file under work/project
#   - bash-sandbox.py dispatches a job on the sandbox package through the runner's own HcDispatchHarness, with a dummy
#     token and one more test, which looks for that token in its own environment and every process's under /proc
#   - the session's Bash call runs the package's tests and that test, and they all pass, and the Write after it, once the
#     command's `cd work/project` is behind it, is approved
#   - a job whose target lists `cd python && uv run --frozen pytest` (this repo's own test command, narrowed to the token
#     probe and tests/targets) is told it in its prompt, runs it in the same sandbox on a copy of this repo's python/ at
#     HEAD, and it passes: uv installs the locked packages and pytest runs
#   - the same job with claude's bubblewrap sandbox taken out of the session script fails that test, so it can fail
#   - afterwards the stand-in holds no sandbox, worktree, run branch, staged file or session, and no Claude Code state
# Usage: bash-sandbox.sh, or through verify.sh --bash-sandbox (run.sh dispatch script -- --bash-sandbox)
set -euo pipefail
here="$(dirname "${BASH_SOURCE[0]}")"
source "$here/../verify-sfct-shared/scripts/env.sh"

[ "$(verify_stack_dispatch)" = 1 ] && [ "$(verify_stack_claude)" = real ] \
	|| { echo "verify: the stand-in does not run the real claude: run launch.sh --dispatch --real-claude (run.sh dispatch script -- --bash-sandbox does)" >&2; exit 1; }
source "$here/lib.sh"
[ -n "$runner" ] && [ -n "$host" ] || { echo "verify: no agent-runner or dispatch-host container for $SFCT_STACK_SUFFIX" >&2; exit 1; }

API=/tmp/scripted-api-stand-in
PORT=8765
api_down() { on_host sh -c "[ -s $API/pid ] && kill \"\$(cat $API/pid)\" 2>/dev/null; rm -f $API/pid; true"; }
# The API keeps the one session's state, so each job gets a fresh one.
api_up() {
	api_down
	on_host sh -c "python3 $API/api.py $PORT >$API/log 2>&1 & echo \$! > $API/pid"
	on_host python3 -c "import socket, time
for _ in range(50):
    try:
        socket.create_connection(('127.0.0.1', $PORT), 1).close(); break
    except OSError:
        time.sleep(0.1)
else:
    raise SystemExit('the scripted API did not start')"
}
trap 'api_down; on_host rm -rf "$API"' EXIT
on_host mkdir -p "$API"
docker exec -i -u lab "$host" sh -c "cat > $API/api.py" <"$here/scripted-api.py"

job() { # <on|off>: one job, its result as JSON
	api_up
	docker exec -i "$runner" python - "$PORT" "$1" <"$here/bash-sandbox.py"
}
bash_result() { jq -r '[.calls[] | select(.tool == "Bash")] as $b | if ($b | length) == 1 then .results[0].result // "" else "no single Bash call" end'; }
# A finished job leaves its pin on the stand-in's workspace, as every run does. These runs are this script's own.
drop_pin() { on_host rm -f "$WORKSPACE/.git/sfct-runs/$(jq -r .run_id <<<"$1")"; }

echo "== the stand-in host before the jobs"
check "the stand-in runs the runner image's claude" "$(on_host claude --version 2>/dev/null || echo 'not a real claude')" "$(docker exec "$runner" claude --version)"
check "the stand-in holds no sandbox yet" "$(on_host sh -c "ls ~/.lab/worktrees 2>/dev/null | wc -l")" "0"

echo "== a job whose session runs the tests the prompt names, with the scripted API and a dummy token"
on="$(job on)"
drop_pin "$on"
check "the runner gives a writing session Bash on the stand-in" "$(jq -r .bash <<<"$on")" "true"
check "the job is done" "$(jq -r '.outcome + (if .failure then ": " + .failure else "" end)' <<<"$on")" "done"
check "the session ran the test command the prompt names" "$(jq -r '[.calls[] | select(.tool == "Bash") | .summary] | join(" | ")' <<<"$on")" "Bash: cd work/project && python -m pytest -q"
result="$(bash_result <<<"$on")"
printf 'the Bash call returned:\n%s\n' "$result"
check "the package's tests and the token probe all pass" "$(grep -Eqx '[0-9]+ passed in [0-9.]+s' <<<"$result" && ! grep -q failed <<<"$result" && echo true || echo false)" "true"
check "the session's next call writes a new file under work/project" \
	"$(jq -r '.calls[1].summary // "no call" | test("^Write /.+/\\.lab/worktrees/[^/]+/[^/]+/work/project/written-after-the-tests\\.txt$")' <<<"$on")" "true"
check "that write is approved, with the test command's cd behind it" "$(jq -r '.results[1] | if .ok then "written" else (.result // "no result") end' <<<"$on")" "written"

echo "== a job whose target lists the repo's own test command, uv run --frozen pytest, on this repo's python/ at HEAD"
docker exec "$runner" sh -c 'rm -rf /tmp/uv-proof && mkdir /tmp/uv-proof'
git -C "$SFCT_VERIFY_REPO_ROOT" archive HEAD python workspaces/agent-lab .github | docker exec -i "$runner" tar x -C /tmp/uv-proof
uv="$(job uv)"
drop_pin "$uv"
docker exec "$runner" rm -rf /tmp/uv-proof
check "the job is done" "$(jq -r '.outcome + (if .failure then ": " + .failure else "" end)' <<<"$uv")" "done"
check "the session ran the verify command the prompt lists" "$(jq -r '[.calls[] | select(.tool == "Bash") | .summary] | join(" | ")' <<<"$uv")" "Bash: cd work/project/python && uv run --frozen pytest tests/test_run_token_probe.py tests/targets -q"
result="$(bash_result <<<"$uv")"
printf 'the Bash call returned:\n%s\n' "$result"
check "uv installs the locked packages and the tests and the token probe pass in the sandbox" "$(grep -Eq '[0-9]+ passed in [0-9.]+s' <<<"$result" && ! grep -Eq 'failed|error' <<<"$result" && echo true || echo false)" "true"
check "the workspace copied back holds no symlink, so uv's python/.venv/lib64 does not reach the mirror" "$(jq -c '.symlinks_in_workspace' <<<"$uv")" "[]"

echo "== the same job with claude's bubblewrap sandbox taken out of the session script"
off="$(job off)"
drop_pin "$off"
result="$(bash_result <<<"$off")"
printf 'the Bash call returned:\n%s\n' "$result"
check "the token probe finds the token under /proc" "$(grep -q 'the run token is readable at' <<<"$result" && grep -Eq '1 failed' <<<"$result" && echo true || echo false)" "true"

echo "== the stand-in host after the jobs"
host_is_clean

if [ "$fails" = 0 ]; then echo "verify: the bash sandbox checks passed"; else echo "verify: $fails check(s) failed" >&2; exit 1; fi
