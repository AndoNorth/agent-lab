#!/usr/bin/env bash
# Registers the verify-owed hooks in this clone's shared git config, so every worktree of the clone runs them.
# Each runs the worktree's own committed scripts/verify-owed.sh and does nothing on a branch that lacks it.
# Config-based hooks need git 2.54 or later; an older git ignores them. Safe to run again.
set -euo pipefail
v="$(git version | awk '{print $3}')"
if [ "$(printf '%s\n' 2.54 "$v" | sort -V | head -1)" != 2.54 ]; then
	echo "git $v does not run config-based hooks (2.54 or later does): the verify-owed hooks will not run" >&2
fi
git config hook.verify-owed-commit.event pre-commit
git config hook.verify-owed-commit.command 'test ! -x scripts/verify-owed.sh || scripts/verify-owed.sh --note'
git config hook.verify-owed-push.event pre-push
git config hook.verify-owed-push.command 'test ! -x scripts/verify-owed.sh || exec scripts/verify-owed.sh --pre-push'
git hook list pre-push 2>/dev/null || true
