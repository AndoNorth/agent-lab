#!/usr/bin/env bash
# A live pass on the sandbox repo, from a clean sandbox to a clean sandbox, with scripts/live-pass.sh: a private Ollama,
# scripts/reset-sandbox.sh, the isolated live stacks, scripts/check-live.sh per ticket (which approves both gates and
# compares every step with what GitHub holds, through scripts/verify-sandbox.sh), then a reset again.
# It writes only to the repo named by SFCT_GITHUB_REPO and needs the sandbox token. It spends local inference and needs a GPU,
# or with --stand-in spends the Claude token a person pastes on the Start page, so it is for the machine that has them. Run doctor.sh first: it refuses a sandbox that holds someone else's leftovers.
# Usage: verify.sh [--ticket KEY|NUMBER]... [--answer] [--cancel] [--allow-reset] [--keep-stack]
#        verify.sh --stand-in [--ticket KEY|NUMBER] [--run ID | --claude-token-file FILE] [--allow-reset] [--keep-stack]
#        verify.sh --rehearse
#   --ticket       a ticket to run, repeatable, default BUG-403 (BUG-404 asks questions: add --answer)
#   --answer       answer clarifying questions with the text check-live.sh holds
#   --cancel       also run the cancel check on a second ticket
#   --allow-reset  the pass may reset leftover agent state it finds in the sandbox (see doctor.sh)
#   --stand-in     the route with no GPU: the stand-in dispatch host runs the real claude on a person's own Claude token (Haiku 5.5),
#                  with no Ollama. The web app starts on its own port for the Start page, where the person pastes the token and
#                  starts the run (live-pass.sh waits for it), or --run ID names a run they started. See live-pass.sh --stand-in
#   --keep-stack   leave the isolated live stacks up at the end, instead of stopping them
#   --rehearse     the same scripts against the mock service of the isolated mock stack, which touches no account:
#                  seed-sandbox.sh twice (the second must change nothing), then the mock reset. verify-sandbox.sh and
#                  reset-sandbox.sh are left out: the mock service serves no issue timeline and no branch listing, so the live
#                  pass is the only place they run
set -euo pipefail
here="$(dirname "${BASH_SOURCE[0]}")"
rehearse=0 keep_stack=0 live=()
while [ $# -gt 0 ]; do
	case "$1" in
		--rehearse) rehearse=1 ;;
		--ticket) live+=(--ticket "${2:?--ticket needs a key or number}"); shift ;;
		--answer | --cancel) live+=("$1") ;;
		--stand-in) live+=("$1") ;;
		--run) live+=(--run "${2:?--run needs a run id}"); shift ;;
		--claude-token-file) live+=(--claude-token-file "${2:?--claude-token-file needs a file}"); shift ;;
		--keep-stack) keep_stack=1 ;;
		--allow-reset) ;; # read by doctor.sh
		*) echo "verify: unknown flag $1" >&2; exit 2 ;;
	esac
	shift
done

if [ "$rehearse" = 1 ]; then
	source "$here/../verify-sfct-shared/scripts/env.sh"
	# A stand-in token and the mock's repo: nothing here can reach GitHub.
	export GITHUB_API_URL="http://localhost:$SFCT_MOCK_APIS_PORT/github" SFCT_GITHUB_REPO=mock/sandbox SFCT_GIT_TOKEN=mock-token-not-a-secret
	cd "$SFCT_VERIFY_REPO_ROOT"
	echo "== seed-sandbox.sh against the mock service"
	./scripts/seed-sandbox.sh
	echo "== seed-sandbox.sh again, which changes nothing"
	./scripts/seed-sandbox.sh
	echo "== the mock service back at its seeds"
	curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null
	echo "verify: the seed script ran against the mock service, and is idempotent"
	exit 0
fi

export SFCT_VERIFY_PROFILE=live
source "$here/../verify-sfct-shared/scripts/env.sh"
source "$here/live-env.sh"
[ "$keep_stack" = 1 ] || live+=(--down)
cd "$SFCT_VERIFY_REPO_ROOT"
case " ${live[*]} " in
	*" --stand-in "*)
		export SFCT_START_PAGE_URL="$SFCT_VERIFY_WEB_URL" SFCT_LIVE_PASS_AFTER_UP="$here/../verify-sfct-shared/scripts/web.sh" ;;
esac
echo "== live-pass.sh ${live[*]}"
./scripts/live-pass.sh "${live[@]}"
echo "verify: the live pass passed"
