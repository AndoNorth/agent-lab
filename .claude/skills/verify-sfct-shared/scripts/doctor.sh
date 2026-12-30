#!/usr/bin/env bash
# Read-only: is this checkout's copy of the stacks worth driving? Run it first, and again whenever a result looks strange.
# Usage: doctor.sh [--no-stack] [--web] [--browser] [--tools-only]
#   --no-stack    skip the stack checks (a domain that starts nothing, or a first look before launch.sh)
#   --web         also check the web app's dev server, Playwright and the browser tools
#   --browser     also start and stop a chrome-devtools-axi session on about:blank, to prove the private bridge works
# It starts and stops nothing, changes nothing, and prints the name of an environment variable, never its value.
# The last line is the verdict, and the exit status is 1 when any check failed.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

check_stack=1 check_web=0 check_browser=0
for arg in "$@"; do
	case "$arg" in
		--no-stack) check_stack=0 ;;
		--web) check_web=1 ;;
		--browser) check_browser=1; check_web=1 ;;
		*) echo "doctor: unknown flag $arg" >&2; exit 2 ;;
	esac
done

failed=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; failed=1; }
info() { echo "info  $*"; }

if [ -e "$(verify_n8n_key_file)" ] && docker info >/dev/null 2>&1 && ! verify_n8n_volume_exists; then
	bad "stale n8n API key file $(verify_n8n_key_file): no n8n volume exists for $SFCT_STACK_SUFFIX. Delete it, or run launch.sh, which does"
fi
if [ -s "$(verify_n8n_key_file)" ] && [ ! -s "$(verify_n8n_mcp_token_file)" ]; then
	bad "no instance MCP token for this copy ($(verify_n8n_mcp_token_file)): it was launched before MCP support. Run cleanup.sh --volumes, then launch.sh"
fi
for tool in docker jq curl git openssl; do
	command -v "$tool" >/dev/null && ok "$tool on PATH" || bad "$tool is not on PATH"
done
docker info >/dev/null 2>&1 && ok "the docker daemon answers" || bad "the docker daemon does not answer"
echo "info  checkout $SFCT_VERIFY_REPO_ROOT, compose suffix $SFCT_STACK_SUFFIX, ports $SFCT_VERIFY_PORT_BASE-$((SFCT_VERIFY_PORT_BASE + 7))"

# Names only. A value never leaves this script.
if [ "$SFCT_VERIFY_PROFILE" = mock ]; then
	if [ -f "$SFCT_N8N_ENV_FILE" ] && [ -f "$SFCT_AGENT_ENV_FILE" ]; then
		for pair in "$SFCT_N8N_ENV_FILE:SFCT_INTEGRATION_KEY" "$SFCT_N8N_ENV_FILE:N8N_ENCRYPTION_KEY" "$SFCT_N8N_ENV_FILE:POSTGRES_PASSWORD" \
			"$SFCT_N8N_ENV_FILE:POSTGRES_NON_ROOT_PASSWORD" "$SFCT_AGENT_ENV_FILE:SFCT_INTEGRATION_KEY"; do
			if [ -n "$(_verify_env_value "${pair%%:*}" "${pair#*:}")" ]; then ok "${pair#*:} is set in $(basename "${pair%%:*}")"; else bad "${pair#*:} is empty in ${pair%%:*}"; fi
		done
		[ "$(_verify_env_value "$SFCT_N8N_ENV_FILE" SFCT_INTEGRATION_KEY)" = "$(_verify_env_value "$SFCT_AGENT_ENV_FILE" SFCT_INTEGRATION_KEY)" ] \
			&& ok "SFCT_INTEGRATION_KEY matches in both env files" || bad "SFCT_INTEGRATION_KEY differs between the two env files"
	else
		info "no env files yet: launch.sh makes them, with fresh random keys"
	fi
	for name in CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_AUTH_TOKEN; do
		[ -z "${!name:-}" ] && ok "$name is not set, so the product agent cannot run on a subscription" || bad "$name is set in this shell: unset it, the mock stack refuses to start with it"
	done
fi

if [ "$check_stack" = 1 ]; then
	if ! verify_stack_is_ours; then
		if verify_projects_exist; then
			bad "containers of $(verify_projects | tr ' ' ',') exist, but this skill did not start them: do not drive them. Pick another SFCT_VERIFY_ID, or stop them yourself"
		else
			bad "no stack started by this skill - run launch.sh"
		fi
	else
		ok "the stack of $SFCT_STACK_SUFFIX was started by this skill ($(verify_stack_backends))"
		own="$(verify_own_published_ports)"
		wanted=(n8n temporal temporal-ui wrapper mock-apis gateway)
		! verify_uses_local_backend || wanted+=(local-backend)
		! verify_uses_jira || wanted+=(jira-tracker)
		while read -r name port; do
			case " ${wanted[*]} " in *" $name "*) ;; *) continue ;; esac
			if ! verify_port_busy "$port"; then
				bad "nothing listens on $port ($name)"
			elif grep -qx "$port" <<<"$own"; then
				ok "port $port ($name) is published by a container of this stack"
			else
				bad "port $port ($name) is owned by pid $(verify_port_owner "$port"), which this skill did not start - do not drive it"
			fi
		done < <(verify_ports)

		profile="$(curl -fs -m 5 "$SFCT_N8N_URL/webhook/profile" 2>/dev/null)"
		if [ "$(jq -r .profile <<<"$profile" 2>/dev/null)" = mock ]; then
			ok "the product answers: $(jq -r '"profile \(.profile), tracker \(.tracker), code host \(.codehost), harness \(.harness)"' <<<"$profile")"
			[ "$(jq -r '.tracker + "/" + .codehost' <<<"$profile")" = "$(verify_stack_backends)" ] \
				&& ok "the backends match the record of this skill" || bad "the product runs $(jq -r '.tracker + "/" + .codehost' <<<"$profile"), the record says $(verify_stack_backends)"
		else
			bad "$SFCT_N8N_URL/webhook/profile does not answer with the mock profile: the workflows are not deployed, or n8n is down"
		fi
		for pair in "wrapper:http://localhost:$SFCT_WRAPPER_PORT/healthz" "mock service:http://localhost:$SFCT_MOCK_APIS_PORT/healthz" \
			"inference gateway:http://localhost:$SFCT_GATEWAY_PORT/healthz" "Temporal UI:http://localhost:$SFCT_TEMPORAL_UI_PORT/"; do
			curl -fs -m 5 -o /dev/null "${pair#*:}" && ok "${pair%%:*} answers" || bad "${pair%%:*} does not answer at ${pair#*:}"
		done
		if verify_uses_local_backend; then
			curl -fs -m 5 -o /dev/null "http://localhost:$SFCT_LOCAL_BACKEND_PORT/healthz" && ok "local-backend answers" || bad "local-backend does not answer on $SFCT_LOCAL_BACKEND_PORT"
		fi
		if verify_uses_jira; then
			curl -fs -m 5 -o /dev/null "http://localhost:$SFCT_JIRA_TRACKER_PORT/healthz" && ok "jira-tracker answers" || bad "jira-tracker does not answer on $SFCT_JIRA_TRACKER_PORT"
		fi
		key_file="$SFCT_VERIFY_REPO_ROOT/stacks/.n8n-api-key$SFCT_STACK_SUFFIX"
		if [ -s "$key_file" ]; then
			count="$(curl -fs -m 10 -H "X-N8N-API-KEY: $(cat "$key_file")" "$SFCT_N8N_URL/api/v1/workflows?limit=250" | jq '[.data[] | select(.active)] | length' 2>/dev/null)"
			[ "${count:-0}" -ge 10 ] && ok "n8n has $count active workflows" || bad "n8n has ${count:-0} active workflows, run launch.sh again to deploy them"
		else
			bad "no n8n API key file for this copy ($key_file)"
		fi
		if ! command -v uv >/dev/null; then
			bad "uv is not on PATH, so mcp.sh cannot reach the MCP servers"
		else
			out="$("$SFCT_VERIFY_SKILL_DIR/scripts/mcp.sh" instance list 2>&1)" && ok "instance MCP server: $(head -1 <<<"$out")" || bad "instance MCP server: $(tail -1 <<<"$out")"
			if ! command -v npx >/dev/null; then
				info "npx is not on PATH, so the n8n-community MCP server was not checked"
			else
				out="$("$SFCT_VERIFY_SKILL_DIR/scripts/mcp.sh" community list 2>&1)" && ok "n8n-community MCP server: $(head -1 <<<"$out")" || info "n8n-community MCP server is not usable (it needs npx and network, no domain depends on it): $(tail -1 <<<"$out")"
			fi
		fi
		# The stand-in dispatch host (launch.sh --dispatch): named so a failed dispatch run starts from what the host looked like.
		if [ "$(verify_stack_dispatch)" = 1 ]; then
			host="$(verify_dispatch_container)"
			runner="$(verify_runner_container)"
			if [ -z "$host" ] || [ "$(docker inspect -f '{{.State.Health.Status}}' "$host" 2>/dev/null)" != healthy ]; then
				bad "the stand-in dispatch host is $([ -n "$host" ] && echo "$host is $(docker inspect -f '{{.State.Status}}/{{.State.Health.Status}}' "$host" 2>/dev/null), not running healthy" || echo missing): run launch.sh --dispatch"
			else
				ok "the stand-in dispatch host is up and healthy ($host), its workspace copy started at commit $(docker exec "$host" cat /run/dispatch/ready 2>/dev/null)"
				info "the stand-in holds $(docker exec -u lab "$host" sh -c 'ls ~/.lab/worktrees 2>/dev/null | wc -l') sandbox(es) and $(docker exec -u lab "$host" git -C /home/lab/workspace log --format=%s 2>/dev/null | grep -c 'dispatch snapshot') dispatch snapshot commit(s)"
				# The fake answers only headless calls, so --version tells the two apart.
				host_claude="$(docker exec "$host" claude --version 2>/dev/null || true)"
				runner_claude="$( [ -n "$runner" ] && docker exec "$runner" claude --version 2>/dev/null || true)"
				if [ "$(verify_stack_claude)" = real ]; then
					[ -n "$host_claude" ] && [ "$host_claude" = "$runner_claude" ] && ok "the stand-in runs the runner image's claude ($host_claude), so a run needs your own Claude token" \
						|| bad "the stand-in should run the runner image's claude ($runner_claude) but answers '$host_claude': run launch.sh --dispatch --real-claude"
				else
					[ -z "$host_claude" ] && ok "the stand-in runs the fake claude" || bad "the stand-in should run the fake claude but answers '$host_claude': run launch.sh --dispatch"
				fi
				[ -s "$SFCT_VERIFY_DISPATCH_KEY" ] && ok "the runner's key for the stand-in is in the evidence directory" || bad "no key at $SFCT_VERIFY_DISPATCH_KEY: run launch.sh --dispatch"
				case "$(jq -r .harness <<<"$profile" 2>/dev/null)" in *hc_dispatch*) ok "the product runs the hc_dispatch harness" ;; *) bad "the product runs harness $(jq -r .harness <<<"$profile" 2>/dev/null), not hc_dispatch" ;; esac
				if [ -n "$runner" ] && docker exec "$runner" hc machine ls 2>/dev/null | jq -e '[.machines[].name] | index("dispatch-stand-in")' >/dev/null 2>&1; then
					ok "hc on the runner is paired with the stand-in (dispatch-stand-in)"
				else
					info "hc on the runner is not paired with the stand-in yet: the first run pairs it"
				fi
			fi
		fi
		open="$(curl -fs -m 10 "$SFCT_N8N_URL/webhook/runs" 2>/dev/null | jq -r '[.[]? | select(.state | IN("COMPLETED","CANCELLED") | not)] | length' 2>/dev/null)"
		info "runs not finished on this copy: ${open:-unknown}"
	fi
fi

if [ "$check_web" = 1 ]; then
	[ -x "$SFCT_VERIFY_REPO_ROOT/web/node_modules/.bin/vp" ] && ok "web/node_modules is installed" || bad "web/node_modules is missing: run 'cd web && npm ci'"
	command -v node >/dev/null && ok "node $(node --version)" || bad "node is not on PATH"
	[ -d "$SFCT_VERIFY_SKILLS_ROOT/node_modules/@playwright/test" ] && ok "Playwright is installed" || bad "Playwright is not installed: run $SFCT_VERIFY_SKILL_DIR/scripts/setup.sh"
	[ -x "$SFCT_VERIFY_CHROME" ] && ok "browser binary $SFCT_VERIFY_CHROME" || { [ "$SFCT_VERIFY_BROWSER" = attach ] && info "no Playwright Chromium, so only the axi driver can run" || bad "no Chromium found under ~/.cache/ms-playwright (set SFCT_VERIFY_CHROME)"; }
	command -v chrome-devtools-axi >/dev/null && ok "chrome-devtools-axi on PATH, session $CHROME_DEVTOOLS_AXI_SESSION" || bad "chrome-devtools-axi is not on PATH"
	if [ "$check_stack" = 1 ]; then
		pid="$(cat "$SFCT_VERIFY_WEB_PIDFILE" 2>/dev/null || true)"
		owner="$(verify_port_owner "$SFCT_VERIFY_WEB_PORT")"
		if [ -z "$owner" ]; then
			bad "nothing listens on port $SFCT_VERIFY_WEB_PORT (web) - run launch.sh --web"
		elif [ -z "$pid" ] || [ "$(ps -o pgid= -p "$owner" 2>/dev/null | tr -d ' ')" != "$pid" ]; then
			bad "port $SFCT_VERIFY_WEB_PORT is owned by pid $owner, which this skill did not start - do not drive it"
		else
			ok "port $SFCT_VERIFY_WEB_PORT is owned by the web app this skill started (pid $owner, group $pid)"
			case "$(readlink "/proc/$owner/cwd")/" in "$SFCT_VERIFY_REPO_ROOT"/*) ok "the web app runs from this checkout" ;; *) bad "the web app runs from $(readlink "/proc/$owner/cwd"), not $SFCT_VERIFY_REPO_ROOT" ;; esac
			curl -fs -m 5 "$SFCT_VERIFY_WEB_URL/" | grep -q '<div id="root"' && ok "the web app serves the page" || bad "the web app does not serve its page"
			[ "$(curl -fs -m 10 "$SFCT_VERIFY_WEB_URL/webhook/profile" 2>/dev/null | jq -r .profile 2>/dev/null)" = mock ] \
				&& ok "the web app's /webhook proxy reaches this copy's n8n" || bad "the web app's /webhook proxy does not reach $SFCT_N8N_URL"
		fi
	fi
fi

if [ "$SFCT_VERIFY_BROWSER" = attach ] && { [ "$check_browser" = 1 ] || [ "$check_web" = 1 ]; }; then
	if curl -fs -m 5 "$SFCT_VERIFY_CDP_URL/json/version" >/dev/null 2>&1; then ok "the browser at $SFCT_VERIFY_CDP_URL answers the DevTools protocol"; else bad "nothing answers the DevTools protocol at $SFCT_VERIFY_CDP_URL (start the browser with remote debugging on, then retry)"; fi
fi

if [ "$check_browser" = 1 ] && [ "$SFCT_VERIFY_BROWSER" = launch ]; then
	if chrome-devtools-axi open about:blank >/dev/null 2>&1; then ok "chrome-devtools-axi launched Chrome"; else bad "chrome-devtools-axi could not launch Chrome"; fi
	chrome-devtools-axi stop >/dev/null 2>&1
fi

if [ "$failed" = 0 ]; then echo "doctor: worth driving"; else echo "doctor: NOT worth driving, fix the FAIL lines first"; fi
exit "$failed"
