#!/usr/bin/env bash
# Checks the AI workspace template: required files, the CLAUDE.md link to AGENTS.md, agent frontmatter, pipelines that name known step types and
# existing agents, no lab-specific paths, and a preflight that passes in a fresh copy.
# Usage: check-workspace-template.sh [DIR]   (default: workspace-template/ in this repository)
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
dir="$(cd "${1:-$root/workspace-template}" && pwd)"
fails=0
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
ok() { echo "PASS  $*"; }

for f in AGENTS.md README.md repos/INDEX.md pipelines/default.yaml .claude/preflight.sh .claude/settings.json .claude/agents/worker.md .claude/agents/observer.md .claude/agents/investigator.md .claude/agents/shaper.md domains.yaml locks.yaml intent/README.md adr/README.md .claude/skills/grill-with-docs/SKILL.md .claude/skills/to-spec/SKILL.md .claude/skills/LICENSE-mattpocock-skills pipelines/shaped.yaml pipelines/investigate-first.yaml .claude/skills/superpowers-spec/SKILL.md .claude/skills/LICENSE-superpowers .claude/skills/drawio/SKILL.md; do
	[ -f "$dir/$f" ] && ok "$f present" || fail "$f missing"
done
for s in "$dir"/.claude/skills/*/SKILL.md; do
	name="$(basename "$(dirname "$s")")"
	head -1 "$s" | grep -qx -- '---' && grep -q "^name: $name\$" "$s" && grep -q '^description: ' "$s" \
		&& ok "skill $name has frontmatter" || fail "skill $name: frontmatter needs name: $name and a description"
done
grep -q 'Matt Pocock' "$dir/.claude/skills/LICENSE-mattpocock-skills" && grep -q 'MIT License' "$dir/.claude/skills/LICENSE-mattpocock-skills" \
	&& ok "the vendored skills keep their MIT licence and attribution" || fail "the vendored skills need the upstream MIT licence with its attribution"
for s in grill-with-docs to-spec; do
	grep -q 'LICENSE-mattpocock-skills' "$dir/.claude/skills/$s/SKILL.md" && ok "skill $s names its licence" || fail "skill $s must point at LICENSE-mattpocock-skills"
done
grep -q 'Jesse Vincent' "$dir/.claude/skills/LICENSE-superpowers" && grep -q 'MIT License' "$dir/.claude/skills/LICENSE-superpowers" \
	&& grep -q 'LICENSE-superpowers' "$dir/.claude/skills/superpowers-spec/SKILL.md" \
	&& ok "the superpowers-spec skill keeps its MIT licence and attribution" || fail "superpowers-spec must point at the upstream MIT licence with its attribution"
[ "$(readlink "$dir/.claude/CLAUDE.md" 2>/dev/null)" = "../AGENTS.md" ] && ok ".claude/CLAUDE.md links to AGENTS.md" || fail ".claude/CLAUDE.md must be a symlink to ../AGENTS.md, or Claude Code never loads AGENTS.md"
[ -x "$dir/.claude/preflight.sh" ] && ok "preflight.sh is executable" || fail "preflight.sh is not executable"

for a in "$dir"/.claude/agents/*.md; do
	name="$(basename "$a" .md)"
	head -1 "$a" | grep -qx -- '---' && grep -q "^name: $name\$" "$a" && grep -q '^description: ' "$a" \
		&& ok "agent $name has frontmatter" || fail "agent $name: frontmatter needs name: $name and a description"
done

# Pipelines are validated by python/pipelines.py, the same loader the factory uses.
(cd "$root/python" && uv run --frozen python - "$dir" <<'PY'
import sys, pathlib
import pipelines
d = pathlib.Path(sys.argv[1])
agents = {p.stem for p in (d / ".claude/agents").glob("*.md")}
try:
    reg = pipelines.load_dir(d / "pipelines", agents=agents)
except pipelines.PipelineError as e:
    print(f"FAIL  {e}")
    sys.exit(1)
for t in pipelines.SPEC_TEMPLATES:
    if not (d / "spec-templates" / f"{t}.md").is_file():
        print(f"FAIL  spec template {t} has no spec-templates/{t}.md")
        sys.exit(1)
# The drawio skill's example is the engine's own idea of a figure source, so the file a shaper copies from it exports.
import re
from agent_runner.artifacts import ArtifactError, check_drawio
skill = (d / ".claude/skills/drawio/SKILL.md").read_text()
block = re.search(r"```xml\n(.*?)```", skill, re.S)
try:
    check_drawio(block.group(1) if block else "")
except ArtifactError as e:
    print(f"FAIL  the drawio skill's example is not a figure source: {e.detail or e.reason}")
    sys.exit(1)
print("PASS  the drawio skill's example is a valid figure source")
print(f"PASS  every spec template has its file ({', '.join(pipelines.SPEC_TEMPLATES)})")
print(f"PASS  pipelines valid ({len(reg.pipelines)}), step types known, agents exist")
PY
) || fails=$((fails + 1))

if grep -rnE --exclude-dir=.git '/opt/agent-lab|agent-driver' "$dir" >/dev/null; then
	fail "lab-specific text in the template:"; grep -rnE --exclude-dir=.git '/opt/agent-lab|agent-driver' "$dir" | head -5
else ok "no lab-specific paths or names"; fi

copy="$(mktemp -d)"
cp -a "$dir"/. "$copy"/
(cd "$copy" && git init -q && ./.claude/preflight.sh worker >/dev/null) && ok "preflight passes in a fresh copy" || fail "preflight fails in a fresh copy"
rm -rf "$copy"

# A platform layer is part of the contract: FAIL lines and a bare non-zero exit fail the preflight, WARN lines do not.
platform_case() { # <name> <body of platform-preflight.sh> <expected exit>
	local c; c="$(mktemp -d)"; cp -a "$dir"/. "$c"/
	printf '#!/usr/bin/env bash\n%s\n' "$2" >"$c/.claude/platform-preflight.sh"; chmod +x "$c/.claude/platform-preflight.sh"
	local got=0; (cd "$c" && git init -q && ./.claude/preflight.sh worker >/dev/null 2>&1) || got=$?
	[ "$got" = "$3" ] && ok "platform layer: $1" || fail "platform layer: $1 (exit $got, wanted $3)"
	rm -rf "$c"
}
platform_case "a FAIL line fails the preflight" 'echo "FAIL  cluster is down"; exit 1' 1
platform_case "a WARN line does not" 'echo "WARN  mirror is old"; exit 0' 0
platform_case "a silent non-zero exit fails" 'exit 3' 1
platform_case "it receives the profile" '[ "$1" = worker ] || { echo "FAIL  no profile"; exit 1; }' 0

[ "$fails" -eq 0 ] && echo "workspace template ok" || { echo "workspace template: $fails failed"; exit 1; }
