#!/usr/bin/env bash
# One attempt: clone the seeded repo, run a harness against Ollama, verify with the pristine tests.
# usage: run-attempt.sh <model-tag> <label> <attempt-n>
# env:   AIATM_ISSUE_ID (default truncate-suffix), AIATM_HARNESS=claude_code|opencode|pi|codex (default claude_code)
#        AIATM_CC_MODE=bare|full (claude_code only), AIATM_OLLAMA_URL, AIATM_PROXY_PORT, AIATM_ATTEMPT_TIMEOUT_S (see lib.sh)
#        AIATM_HARNESS_MODEL_ARG, AIATM_EXTRA_CLAUDE_FLAGS (claude_code only)
# Each harness writes its native JSON event stream to $OUT/stream.jsonl; summarize.py reads it per harness.
# All harness settings live in throwaway config under $DATA, never in the user's real config.
set -uo pipefail
source "$(dirname "$0")/lib.sh"
MODEL="$1"; LABEL="$2"; N="$3"
AIATM_HARNESS="${AIATM_HARNESS:-claude_code}"
RUN_ID="${LABEL}-${N}"
OUT="$DATA/attempts/$RUN_ID"
rm -rf "$OUT"; mkdir -p "$OUT"
WS="$OUT/ws"
git clone -q "$DATA/origin.git" "$WS"
mkdir -p "$DATA/claude-config" "$DATA/home"

PROMPT="$(cat "$ISSUE_DIR/$(issue_field issue_file)")

Implement the fix. $(issue_field plan)"
VIA_PROXY="http://127.0.0.1:$AIATM_PROXY_PORT/run/$RUN_ID"
CLAUDE_MODEL="${AIATM_HARNESS_MODEL_ARG:-$MODEL}"   # AIATM_HARNESS_MODEL_ARG overrides the name the harness sees (proof 10)
echo "$AIATM_HARNESS" >"$OUT/harness"

run_claude_code() {
  # AIATM_CC_MODE=bare: --bare (3 tools, tiny prompt). AIATM_CC_MODE=full: normal prompt, six tools, clean HOME so no user CLAUDE.md leaks in.
  local mode_flags
  if [ "${AIATM_CC_MODE:-bare}" = bare ]; then mode_flags="--bare"; else mode_flags="--tools Read,Edit,Write,Glob,Grep,Bash"; fi
  env -u ANTHROPIC_AUTH_TOKEN -u CLAUDE_CODE_OAUTH_TOKEN \
    HOME="$DATA/home" CLAUDE_CONFIG_DIR="$DATA/claude-config" \
    ANTHROPIC_BASE_URL="$VIA_PROXY" ANTHROPIC_API_KEY=ollama \
    ANTHROPIC_MODEL="$CLAUDE_MODEL" ANTHROPIC_DEFAULT_HAIKU_MODEL="$CLAUDE_MODEL" \
    ANTHROPIC_DEFAULT_SONNET_MODEL="$CLAUDE_MODEL" ANTHROPIC_DEFAULT_OPUS_MODEL="$CLAUDE_MODEL" \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1 \
    claude -p "$PROMPT" --output-format stream-json --verbose --model "$CLAUDE_MODEL" \
      --allowedTools "Read,Edit,Write,Glob,Grep,Bash(python -m pytest:*),Bash(python3 -m pytest:*),Bash(pytest:*)" \
      --permission-mode dontAsk --disable-slash-commands $mode_flags --no-session-persistence ${AIATM_EXTRA_CLAUDE_FLAGS:-}
}

run_opencode() {
  local home="$DATA/oc-home"; mkdir -p "$home"/{config,data,cache,state}
  cat >"$OUT/opencode.json" <<EOF
{"\$schema":"https://opencode.ai/config.json",
 "provider":{"ollama":{"npm":"@ai-sdk/openai-compatible","name":"Ollama","options":{"baseURL":"$VIA_PROXY/v1"},"models":{"$MODEL":{"name":"$MODEL"}}}},
 "permission":{"edit":"allow","bash":{"python3 -m pytest*":"allow","python -m pytest*":"allow","pytest*":"allow","*":"deny"}},
 "autoupdate":false,"share":"disabled"}
EOF
  env XDG_CONFIG_HOME="$home/config" XDG_DATA_HOME="$home/data" XDG_CACHE_HOME="$home/cache" XDG_STATE_HOME="$home/state" \
    OPENCODE_CONFIG="$OUT/opencode.json" OPENCODE_DISABLE_AUTOUPDATE=1 \
    opencode run -m "ollama/$MODEL" --format json "$PROMPT"
}

run_pi() {
  mkdir -p "$OUT/pi-agent"
  cat >"$OUT/pi-agent/models.json" <<EOF
{"providers":{"ollama":{"baseUrl":"$VIA_PROXY/v1","api":"openai-completions","apiKey":"ollama",
 "compat":{"supportsDeveloperRole":false,"supportsReasoningEffort":false},"models":[{"id":"$MODEL","contextWindow":32768,"maxTokens":4096}]}}}
EOF
  env PI_CODING_AGENT_DIR="$OUT/pi-agent" PI_OFFLINE=1 \
    pi --provider ollama --model "$MODEL" --mode json -p --no-session --no-context-files --no-skills --no-extensions "$PROMPT"
}

run_codex() {
  # Direct to Ollama's /v1/responses: through the proxy codex reported "error sending request" and no request reached the proxy.
  # Usage therefore comes from codex's own turn.completed event.
  mkdir -p "$OUT/codex-home"
  cat >"$OUT/codex-home/config.toml" <<EOF
model = "$MODEL"
model_provider = "ollama_spike"
approval_policy = "never"
sandbox_mode = "workspace-write"
[model_providers.ollama_spike]
name = "Ollama"
base_url = "$AIATM_OLLAMA_URL/v1"
wire_api = "responses"
EOF
  env CODEX_HOME="$OUT/codex-home" OPENAI_API_KEY=ollama \
    codex exec --skip-git-repo-check --json "$PROMPT"
}

START=$(date +%s.%N)
(
  cd "$WS"
  export -f "run_$AIATM_HARNESS"; export PROMPT VIA_PROXY CLAUDE_MODEL MODEL OUT DATA AIATM_OLLAMA_URL AIATM_PROXY_PORT
  setsid timeout --signal=TERM --kill-after=10 "$AIATM_ATTEMPT_TIMEOUT_S" bash -c "run_$AIATM_HARNESS" \
    >"$OUT/stream.jsonl" 2>"$OUT/stderr.txt" </dev/null
  echo $? >"$OUT/exit_code"
)
END=$(date +%s.%N)
echo "$START $END" >"$OUT/times"

# Verify against the pristine tests, so editing the tests cannot pass.
cd "$WS"
git add -A -N . 2>/dev/null
git diff --stat >"$OUT/diff.stat" 2>&1
git diff >"$OUT/diff.patch" 2>&1
git status --porcelain >"$OUT/status.txt"
git checkout -q "origin/main" -- $(issue_field restore_before_verify) 2>/dev/null
bash -c "$(issue_field verify_command)" >"$OUT/verify.txt" 2>&1
echo $? >"$OUT/verify_exit"
AIATM_HARNESS="$AIATM_HARNESS" python3 "$SPIKE_DIR/summarize.py" "$OUT" "$MODEL" "$LABEL" "$N" | tee "$OUT/summary.json"
