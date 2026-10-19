#!/usr/bin/env bash
# Brings the isolated mock stack up with the hourly run-start cap raised, which check-guardrails.sh needs.
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts"
"$S/launch.sh"
"$S/doctor.sh"
