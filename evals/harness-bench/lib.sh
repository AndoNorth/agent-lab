# Shared settings for the benchmark scripts. Source it; do not run it.
SPIKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Scratch output (clones, raw event streams, proxy log). Never inside the repo.
DATA="${SFCT_SPIKE_DATA:-$HOME/.cache/harness-bench}"
mkdir -p "$DATA"
SFCT_PROXY_PORT="${SFCT_PROXY_PORT:-11500}"
SFCT_OLLAMA_URL="${SFCT_OLLAMA_URL:-http://127.0.0.1:11434}"
SFCT_ATTEMPT_TIMEOUT_S="${SFCT_ATTEMPT_TIMEOUT_S:-600}"
# The seeded issue under issues/<ID>/ (issue.json describes it).
SFCT_ISSUE_ID="${SFCT_ISSUE_ID:-truncate-suffix}"
ISSUE_DIR="$SPIKE_DIR/issues/$SFCT_ISSUE_ID"
issue_field() { python3 -c "import json,sys; v=json.load(open('$ISSUE_DIR/issue.json'))['$1']; print(v if isinstance(v,str) else ' '.join(v))"; }
