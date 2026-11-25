#!/usr/bin/env bash
# Checks the AI workspace template: required files, agent frontmatter, pipelines that name known step types and
# existing agents, no lab-specific paths, and a preflight that passes in a fresh copy.
# Usage: check-workspace-template.sh [DIR]   (default: workspace-template/ in this repository)
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
dir="$(cd "${1:-$root/workspace-template}" && pwd)"
fails=0
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
ok() { echo "PASS  $*"; }

for f in AGENTS.md README.md repos/INDEX.md pipelines/default.yaml .claude/preflight.sh .claude/settings.json .claude/agents/worker.md .claude/agents/observer.md; do
	[ -f "$dir/$f" ] && ok "$f present" || fail "$f missing"
done
[ -x "$dir/.claude/preflight.sh" ] && ok "preflight.sh is executable" || fail "preflight.sh is not executable"

for a in "$dir"/.claude/agents/*.md; do
	name="$(basename "$a" .md)"
	head -1 "$a" | grep -qx -- '---' && grep -q "^name: $name\$" "$a" && grep -q '^description: ' "$a" \
		&& ok "agent $name has frontmatter" || fail "agent $name: frontmatter needs name: $name and a description"
done

# Step types come from the Step enum in python/ticket_agent/models.py, plus the types the pipeline work adds.
(cd "$root/python" && uv run --frozen python - "$dir" <<'PY'
import sys, pathlib
from ruamel.yaml import YAML
dirp = pathlib.Path(sys.argv[1]); from ticket_agent.models import Step
known = {s.value for s in Step} | {"validate"}
agents = {p.stem for p in (dirp / ".claude/agents").glob("*.md")}
bad = 0; ids = set()
for f in sorted((dirp / "pipelines").glob("*.yaml")):
    d = YAML(typ="safe").load(f)
    if d.get("id") in ids: print(f"FAIL  {f.name}: duplicate id {d.get('id')}"); bad += 1
    ids.add(d.get("id"))
    if not d.get("steps"): print(f"FAIL  {f.name}: no steps"); bad += 1
    for s in d.get("steps", []):
        if s.get("type") not in known: print(f"FAIL  {f.name}: unknown step type {s.get('type')}"); bad += 1
        if s.get("agent") and s["agent"] not in agents: print(f"FAIL  {f.name}: step {s['type']} names missing agent {s['agent']}"); bad += 1
if "default" not in ids: print("FAIL  no pipeline with id default"); bad += 1
if not bad: print(f"PASS  pipelines valid ({len(ids)}), step types known, agents exist")
sys.exit(1 if bad else 0)
PY
) || fails=$((fails + 1))

if grep -rnE '/opt/agent-lab|ozzy|campbell|syntrix|agent-driver' "$dir" >/dev/null; then
	fail "lab-specific text in the template:"; grep -rnE '/opt/agent-lab|ozzy|campbell|syntrix|agent-driver' "$dir" | head -5
else ok "no lab-specific paths or names"; fi

copy="$(mktemp -d)"
cp -a "$dir"/. "$copy"/
(cd "$copy" && git init -q && ./.claude/preflight.sh worker >/dev/null) && ok "preflight passes in a fresh copy" || fail "preflight fails in a fresh copy"
rm -rf "$copy"

[ "$fails" -eq 0 ] && echo "workspace template ok" || { echo "workspace template: $fails failed"; exit 1; }
