#!/usr/bin/env bash
# Brings the isolated mock stack up with the web app's dev server, proxied to it, and runs the doctor on it.
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts"
"$S/launch.sh" --web
"$S/doctor.sh" --web
