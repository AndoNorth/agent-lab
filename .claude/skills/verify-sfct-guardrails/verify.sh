#!/usr/bin/env bash
# The guardrails, from the cheapest proof to the slowest:
#   1. scripts/check-env-names.sh: every variable this repository introduced is SFCT_*, and nothing outside the deploy
#      script assigns GITHUB_TOKEN or GITLAB_TOKEN
#   2. the unit tests that prove the harness gets no git token or remote, the runner refuses a Claude subscription, and
#      the budget and guardrail rules of the workflow, and the four step prompts fence ticket text as data (python/tests)
#   3. scripts/check-guardrails.sh on the isolated mock stack: budget, pause, retries, the shared inference limit, Dev
#      reset, the worker offline and the run-start cap. About 4.5 minutes. It stops the worker of this copy and starts it again.
# Usage: verify.sh [--skip-offline] [--quick]
#   --skip-offline   leave out the worker-offline section of check-guardrails.sh
#   --quick          only 1 and 2, which need no stack
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-sfct-shared/scripts/env.sh"

offline=() quick=0
for arg in "$@"; do
	case "$arg" in
		--skip-offline) offline=(--skip-offline) ;;
		--quick) quick=1 ;;
		*) echo "verify: unknown flag $arg" >&2; exit 2 ;;
	esac
done

echo "== check-env-names.sh"
"$SFCT_VERIFY_REPO_ROOT/scripts/check-env-names.sh"

echo "== no git token in the harness environment, no subscription, the budget and guardrail rules"
(
	cd "$SFCT_VERIFY_REPO_ROOT/python"
	uv run --frozen pytest -q \
		"tests/runner/test_jobs.py::test_the_harness_environment_and_workspace_hold_no_token_or_remote" \
		"tests/runner/test_jobs.py::test_the_credential_is_passed_inline_and_never_written_to_the_publish_config" \
		tests/runner/test_guard.py tests/runner/test_trace.py tests/runner/test_ticket_text.py tests/ticket_agent/test_budget.py tests/ticket_agent/test_guardrails.py
)

[ "$quick" = 0 ] || { echo "verify: the guardrail checks that need no stack passed"; exit 0; }
[ "$(verify_stack_backends)" = github/github ] || { echo "verify: the stack is not on the mock tracker and code host, run launch.sh" >&2; exit 1; }
echo "== check-guardrails.sh"
"$SFCT_VERIFY_REPO_ROOT/scripts/check-guardrails.sh" "${offline[@]}"
echo "verify: the guardrail checks passed"
