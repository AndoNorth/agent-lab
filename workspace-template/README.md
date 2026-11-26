# AI workspace template

The directory the factory dispatches agents into.
Copy it, fill in `repos/` for your own repositories, and deploy the copy next to the factory.

- `AGENTS.md` - what every session reads first.
- `.claude/agents/` - the roster a pipeline step can name.
- `.claude/preflight.sh` - the SessionStart check, extend it for what your repos need.
- `.claude/settings.json` - permissions and hooks.
- `pipelines/` - one YAML file per pipeline, `default.yaml` reproduces the factory's built-in flow.
- `repos/` - an index and one card per target repository.

Check the template with `.claude/skills/verify-aiatm-shared/scripts/run.sh workspace`.

The wrapper reads `pipelines/` from `AIATM_PIPELINES_DIR` (empty means the built-in flow, as before).
A run may name a pipeline with `pipeline` on `POST /runs`, and falls back to `default`.
Until the workflow can drive other step lists, only a pipeline that lists the built-in steps in order can start a run.
