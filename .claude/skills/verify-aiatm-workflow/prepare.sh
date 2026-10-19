#!/usr/bin/env bash
# Brings the isolated mock stack up with the mock tracker and code host, which check-ticket-agent.sh needs. verify.sh
# switches to the file tracker and the local code host for the second check, and the next prepare switches back.
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts"
"$S/launch.sh"
"$S/doctor.sh"
