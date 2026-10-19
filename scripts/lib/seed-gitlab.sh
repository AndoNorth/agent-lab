# The GitLab half of scripts/seed-sandbox.sh, chosen by AIATM_CODEHOST_BACKEND=gitlab. Source it, do not run it.
#
# Seeds the GitLab sandbox project the live profile works on:
#   1. the default branch, as one commit of seeds/sandbox-package/, when the project has no commits
#   2. protection of the default branch: nobody pushes to it, so a change needs a merge request and a leaked token
#      cannot rewrite it
# No issues and no labels: the tickets live in the tracker (JIRA).
# It is idempotent: a project with commits is left alone, and a branch that is already protected the same way is left
# alone. Every request is built under /projects/$GITLAB_PROJECT, so nothing else can be reached.
#
# Environment (the environment first, then a stack .env):
#   GITLAB_PROJECT        group/name path of the project, required
#   GITLAB_URL            default https://gitlab.com
#   AIATM_GIT_TOKEN       a project access token, see docs/dev-env-setup.md#the-gitlab-sandbox-project-live
#   AIATM_GIT_CLONE_URL   where the first commit is pushed, default $GITLAB_URL/$GITLAB_PROJECT.git

GL_PROJECT="${GITLAB_PROJECT:-}"
[ -n "$GL_PROJECT" ] || GL_PROJECT="$(env_file_value GITLAB_PROJECT)"
GL_URL="${GITLAB_URL:-}"
[ -n "$GL_URL" ] || GL_URL="$(env_file_value GITLAB_URL)"
GL_URL="${GL_URL:-https://gitlab.com}"
GL_URL="${GL_URL%/}"
[ -n "$GL_PROJECT" ] || { echo "GITLAB_PROJECT is not set, in the environment or in a stack .env: use the group/name path of the sandbox project" >&2; exit 1; }
[[ "$GL_PROJECT" =~ ^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)+$ ]] || { echo "GITLAB_PROJECT must look like group/name" >&2; exit 1; }
GL_ENC="${GL_PROJECT//\//%2F}"
TOKEN="${AIATM_GIT_TOKEN:-}"
[ -n "$TOKEN" ] || TOKEN="$(env_file_value AIATM_GIT_TOKEN)"
[ -n "$TOKEN" ] || { echo "AIATM_GIT_TOKEN is not set, in the environment or in a stack .env" >&2; exit 1; }

STATUS=""
BODY=""
gl() {  # gl METHOD PATH [JSON]: one request under the project, sets STATUS and BODY
  local method="$1" path="$2" data="${3:-}" out
  local args=(-s -m 30 --config - -w $'\n%{http_code}' -X "$method" "$GL_URL/api/v4/projects/$GL_ENC$path" -H 'User-Agent: ai-atm-seed')
  [ -n "$data" ] && args+=(-H 'Content-Type: application/json' -d "$data")
  out="$(printf 'header = "PRIVATE-TOKEN: %s"\n' "$TOKEN" | curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

gl_refused() {  # gl_refused WHAT PERMISSION
  echo "refused: $1 (HTTP $STATUS). The token needs $2 on $GL_PROJECT." >&2
  echo "  GitLab said: $(jq -r '.message // .error // empty' <<<"$BODY" 2>/dev/null | head -c 200)" >&2
  exit 1
}

CREATED=0
KEPT=0

gl GET ""
case "$STATUS" in
  200) ;;
  404) echo "cannot see $GL_PROJECT (HTTP 404): the project does not exist, or the token cannot read it" >&2; exit 1 ;;
  401) echo "GitLab rejected the token (HTTP 401)" >&2; exit 1 ;;
  *) echo "unexpected answer reading $GL_PROJECT (HTTP $STATUS)" >&2; exit 1 ;;
esac
[ "$(jq -r '.path_with_namespace | ascii_downcase' <<<"$BODY")" = "$(tr 'A-Z' 'a-z' <<<"$GL_PROJECT")" ] \
  || { echo "GitLab answered for $(jq -r .path_with_namespace <<<"$BODY"), not $GL_PROJECT: refusing to write" >&2; exit 1; }
echo "seeding $GL_PROJECT"

# ---------------------------------------------------------------------------- 1. the first commit
if [ "$(jq -r '.empty_repo' <<<"$BODY")" = "true" ]; then
  if seed_push_first_commit "${AIATM_GIT_CLONE_URL:-$GL_URL/$GL_PROJECT.git}" oauth2; then
    echo "  created main from seeds/sandbox-package"
    CREATED=$((CREATED + 1))
  else
    echo "refused: the first commit could not be pushed. The token needs the write_repository scope and the Developer role or higher on $GL_PROJECT." >&2
    echo "$PUSH_ERROR" >&2
    exit 1
  fi
  gl GET ""
  [ "$STATUS" = 200 ] || { echo "could not read $GL_PROJECT after the push (HTTP $STATUS)" >&2; exit 1; }
else
  echo "  the project has commits, leaving the code alone"
  KEPT=$((KEPT + 1))
fi

# ---------------------------------------------------------------------------- 2. protect the default branch
BRANCH="$(jq -r '.default_branch // empty' <<<"$BODY")"
[ -n "$BRANCH" ] || { echo "$GL_PROJECT has no default branch to protect" >&2; exit 1; }
BRANCH_ENC="${BRANCH//\//%2F}"

protect=true
gl GET "/protected_branches/$BRANCH_ENC"
case "$STATUS" in
  200)
    if [ "$(jq -r '([.push_access_levels[].access_level] | all(. == 0)) and (.allow_force_push | not)' <<<"$BODY")" = "true" ]; then
      echo "  $BRANCH is already protected"
      KEPT=$((KEPT + 1))
      protect=false
    else
      # Protection that lets someone push is replaced. The branch is unprotected for the moment between the two calls.
      gl DELETE "/protected_branches/$BRANCH_ENC"
      [ "$STATUS" = 204 ] || gl_refused "replacing the protection of $BRANCH" "the api scope and the Maintainer role"
    fi
    ;;
  404) ;;
  401 | 403) gl_refused "reading the protection of $BRANCH" "the api scope and the Maintainer role" ;;
  *) echo "unexpected answer reading the protection of $BRANCH (HTTP $STATUS)" >&2; exit 1 ;;
esac
if $protect; then
  gl POST "/protected_branches" "$(jq -nc --arg n "$BRANCH" '{name: $n, push_access_level: 0, merge_access_level: 40, allow_force_push: false}')"
  case "$STATUS" in
    201) echo "  protected $BRANCH: no direct push, merge requests merged by Maintainers"; CREATED=$((CREATED + 1)) ;;
    401 | 403) gl_refused "protecting $BRANCH" "the api scope and the Maintainer role" ;;
    *) echo "unexpected answer protecting $BRANCH (HTTP $STATUS)" >&2; exit 1 ;;
  esac
fi

echo "done: $CREATED created, $KEPT already there"
