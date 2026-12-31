# AI workspace template

The directory the factory dispatches agents into.
Copy it, fill in `repos/` for your own repositories, and deploy the copy next to the factory.

- `AGENTS.md` - what every session reads first.
- `.claude/agents/` - the roster a pipeline step can name.
- `.claude/preflight.sh` - the SessionStart check. Leave it as it is, so a template update replaces it cleanly.
- `.claude/platform-preflight.sh` - not in the template. Add it for what your own repos need (cluster access, toolchain, mirrors).
  `preflight.sh` runs it after the generic checks, passes it the profile (`worker` or `observer`), prints its output, and counts its `FAIL` lines.
  It prints `PASS`, `WARN` or `FAIL` lines, never a secret, changes nothing, and exits non-zero when it fails.
  Without any `FAIL` line, a non-zero exit still fails the preflight.
- `.claude/settings.json` - permissions and hooks.
- `.claude/hooks/` - the command guard: `dangerous-patterns.txt` is the denylist, `deny-dangerous.sh` is the PreToolUse hook on Bash, and `test-guard.sh` is its test suite.
  Put patterns that name your own hosts and paths in `.claude/hooks/local-patterns.txt`, which the guard reads too and the template leaves out.
  Put the test cases for those patterns in `.claude/hooks/local-cases.sh`, which `test-guard.sh` runs after its own (the template leaves it out too).
  Edit the patterns file to tune it, add a block and an allow case to the tests, and run `.claude/hooks/test-guard.sh`.
- `pipelines/` - one YAML file per pipeline, `default.yaml` reproduces the factory's built-in flow, `investigate-first.yaml` and `shaped.yaml` add an investigation or a shaping phase before the code is written, and `spec-only.yaml` shapes the ticket, saves the approved spec on it and stops, so a later run on that ticket starts from the spec.
- `domains.yaml` and `locks.yaml` - the domains and lock types a spec's `factory` block may name. The factory refuses a spec with a value that is not listed.
- `.claude/skills/` - `grill-with-docs` and `to-spec`, adapted from Matt Pocock's skills (MIT, licence kept in `.claude/skills/LICENSE-mattpocock-skills`), and `superpowers-spec`, adapted from the superpowers plugin (MIT, `.claude/skills/LICENSE-superpowers`), which the `shaper` agent uses to open decisions and write the spec. `drawio` is written here, not vendored (draw.io's own skill is AGPL-3.0): it tells the shaper to draw a spec's figure as draw.io XML in `figure-<id>.drawio`, which the engine exports.
- `spec-templates/` - the two spec templates a shaping run may follow, `decision-cards` (the default) and `superpowers`. A pipeline names its default with `spec_template`, and the person may pick the other at Start. Both write the same `spec.json`. `superpowers` is adapted from the superpowers plugin (MIT, `.claude/skills/LICENSE-superpowers`).
- `intent/` - what each product is for and its vocabulary. Shaping sessions read it.
- `adr/` - decisions a shaping session must not reopen.
- `repos/` - an index and one card per target repository.

Check the template with `.claude/skills/verify-sfct-shared/scripts/run.sh workspace`.

The wrapper reads `pipelines/` from `SFCT_PIPELINES_DIR` (empty means the built-in flow, as before).
A run may name a pipeline with `pipeline` on `POST /runs`, and falls back to `default`.
Until the workflow can drive other step lists, only a pipeline that lists the built-in steps in order can start a run.
