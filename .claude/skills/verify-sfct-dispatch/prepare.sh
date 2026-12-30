#!/usr/bin/env bash
# Brings the isolated mock stack up with the stand-in dispatch host and the web app's dev server, then runs the doctor.
# Switching a copy between this and the plain mock stack recreates the agent-runner, wrapper and worker (they all read
# SFCT_HARNESS) and creates or removes the dispatch host.
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-sfct-shared/scripts"
[ $# -eq 0 ] || { echo "prepare: the dispatch domain takes no flags" >&2; exit 2; }
"$S/launch.sh" --dispatch --web
"$S/doctor.sh" --web
