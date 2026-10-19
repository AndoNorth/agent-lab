# The first commit of a sandbox repo, shared by the GitHub and the GitLab seed. Source it, do not run it.
#
#   seed_push_first_commit URL USERNAME   pushes seeds/sandbox-package/ as one commit to branch main of URL, with $TOKEN as
#                                         the password. Returns 1 on a refused push and leaves the redacted git output in
#                                         PUSH_ERROR. The token reaches git through a credential helper that reads the
#                                         environment, so it is not in the remote URL or in .git/config.

seed_push_first_commit() {
  local url="$1" user="$2" work rc=0
  command -v git >/dev/null || { echo "git is required for the first commit" >&2; exit 1; }
  work="$(mktemp -d)"
  cp -R "$REPO_ROOT/seeds/sandbox-package/." "$work/"
  git -C "$work" init -q -b main
  git -C "$work" add -A
  git -C "$work" -c user.name="ticket-agent seed" -c user.email="seed@example.invalid" commit -q -m "Initial commit: the acme sample package"
  SEED_TOKEN="$TOKEN" SEED_USER="$user" GIT_TERMINAL_PROMPT=0 git -C "$work" \
    -c credential.helper= -c 'credential.helper=!f() { echo "username=$SEED_USER"; echo "password=$SEED_TOKEN"; }; f' \
    push -q "$url" main 2>"$work/push.log" || rc=1
  PUSH_ERROR="$(sed "s/$TOKEN/***/g" "$work/push.log" | head -5)"
  rm -rf "$work"
  return $rc
}
