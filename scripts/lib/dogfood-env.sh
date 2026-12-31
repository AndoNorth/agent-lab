# Sourced by the dogfood scripts that read or write the repo of a dogfood pass: the repo defaults to AndoNorth/agent-lab and
# the one-repo token comes from SFCT_GIT_TOKEN, else from the mode-0600 file live-pass.sh --dogfood reads
# (SFCT_DOGFOOD_TOKEN_FILE, default ~/.config/agent-lab/dogfood.env). The stack .env files hold the sandbox's token, which must
# not stand in for it. The token is read here and never printed.
export SFCT_GITHUB_REPO="${SFCT_GITHUB_REPO:-AndoNorth/agent-lab}"
if [ -z "${SFCT_GIT_TOKEN:-}" ]; then
  _tf="${SFCT_DOGFOOD_TOKEN_FILE:-$HOME/.config/agent-lab/dogfood.env}"
  if [ -f "$_tf" ]; then
    [ "$(stat -c %a "$_tf")" = 600 ] || { echo "refusing: $_tf must be mode 600" >&2; exit 1; }
    SFCT_GIT_TOKEN="$(grep -m1 '^SFCT_GIT_TOKEN=' "$_tf" | cut -d= -f2- | sed -E "s/^(['\"])(.*)\1\$/\2/")"
    export SFCT_GIT_TOKEN
  fi
  [ -n "${SFCT_GIT_TOKEN:-}" ] || { echo "refusing: no dogfood token: SFCT_GIT_TOKEN is unset and $_tf is missing or has no SFCT_GIT_TOKEN= line (the stack .env files hold the sandbox's token, which this repo must not get)" >&2; exit 1; }
  unset _tf
fi
