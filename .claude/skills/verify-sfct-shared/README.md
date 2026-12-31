# verify-sfct-*

Skills that let an agent prove a change to the factory works, by driving the product the way its owner does.
`verify-sfct-shared` is the harness.
Each `verify-sfct-<domain>` skill owns one slice of the product and wraps the repository's own check scripts, so the owner's manual test and the agent's test are the same test.

Start with [SKILL.md](SKILL.md).
This file is for someone changing the harness or adding a domain.

## Layout

```
.claude/skills/
  package.json, package-lock.json    the pinned Playwright, shared by every domain (node_modules is gitignored)
  verify-sfct-shared/
    SKILL.md                         how to use the harness
    reporting-evidence.md            how a run reaches a pull request
    features/                        what the harness itself does
    playwright.config.ts             one project per sibling verify.spec.ts
    lib/evidence.ts, lib/product.ts  Playwright helpers
    scripts/                         env, launch, doctor, run, cleanup, list-domains, setup, secrets,
                                     axi-lib, publish-evidence, check-mr-body
  verify-sfct-<domain>/
    SKILL.md                         when to use it, how to run it, what it covers, where the evidence lands
    features/README.md               the map: sub-features, how to reach them, how to drive them, gotchas
    prepare.sh                       optional: starts what the domain needs (calls launch.sh, then a doctor)
    verify.sh                        optional "script" driver: wraps the repository's check scripts
    verify.spec.ts                   optional "playwright" driver
    drive.sh                         optional "axi" driver: the same journey through chrome-devtools-axi
```

## Adding a domain

1. Create `verify-sfct-<name>/` with a `SKILL.md` and a `features/README.md`.
2. Add at least one driver.
   `list-domains.sh` finds the domain by its driver files, so there is nothing to register.
   Make `prepare.sh`, `verify.sh` and `drive.sh` executable and commit them as 100755: `run.sh` stops on one that is not.
3. Source `../verify-sfct-shared/scripts/env.sh` in each script, and never hard-code a port, a URL or a compose project name: `env.sh` exports them for the isolated copy.
4. Do not stop, reset or remove anything the script did not start.
   If a domain needs a different stack, start it through `launch.sh` so the ownership record covers it.
5. Print a failure message that names what was expected, what was observed and what to fix.
6. Add the domain to the table in `SKILL.md` and to the list in `AGENTS.md`.
   A domain that needs the stand-in dispatch host starts it with `launch.sh --dispatch`, see `SKILL.md`.

## Design rules

- Wrap, do not rewrite: a check that exists under `scripts/` is called, not copied.
- The isolated copy is the default and the only thing run unattended.
  The default developer ports are never used.
- No secret value in output or evidence: output goes through `scripts/secrets.sh`, and `run.sh` fails when it finds one in the evidence.
- Evidence outlives the stack: `cleanup.sh` never deletes it.
- The live profile is only reachable from `verify-sfct-sandbox`, and it never starts from an unattended run.
