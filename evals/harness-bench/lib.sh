# Shared settings for the benchmark scripts. Source it; do not run it.
SPIKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Scratch output (clones, raw event streams, proxy log). Never inside the repo.
DATA="${SPIKE_DATA:-$HOME/.cache/harness-bench}"
mkdir -p "$DATA"
PROXY_PORT="${PROXY_PORT:-11500}"
OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
ATTEMPT_TIMEOUT_S="${ATTEMPT_TIMEOUT_S:-600}"
# The seeded issue under issues/<ID>/ (issue.json describes it).
ISSUE_ID="${ISSUE_ID:-truncate-suffix}"
ISSUE_DIR="$SPIKE_DIR/issues/$ISSUE_ID"
issue_field() { python3 -c "import json,sys; v=json.load(open('$ISSUE_DIR/issue.json'))['$1']; print(v if isinstance(v,str) else ' '.join(v))"; }
