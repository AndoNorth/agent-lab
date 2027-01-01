# Software factory alignment: handoff

This folder holds the work that aligns the multiplayer factory in this repo with the ideas in two reference kits.
It was written so that work can continue on another machine.

## Files

- `report.md` is revision 5 of the alignment report. It is the main deliverable.
- `debrief-factory-kit.md` and `debrief-prompt-pack-kit.md` summarise the two kits.
- The kits themselves are not in this repo, because the software factory kit has no licence file.
  The studied versions are the software factory kit v1.9.3 (earlier v1.2.1) and the prompt pack kit v1.1.0, from the team's shared Downloads folder.

## Decisions made

- Adopt the kits' ideas and do not vendor their code.
- n8n is only the API, tracker and code-host adapter layer. Agents hold no tracker or code-host keys. The runner commits and pushes.
- The engine (this repo) and the AI workspace (a separate repo that plugs in through a contract) stay separate.
- The human operator is the standing role. Every agent is task-scoped.
- Calls 1 to 15 of section 10 of the report were decided as the report's recommended defaults.
- floci is not adopted now. Dogwood is a later spike, adopted only if its three triggers hold.

## Filed work

- Issues #174 (baseline of the base commit), #175 (tolerant acceptance heading and issue templates), #176 (merge request title convention) and #177 (operator principle).
- #177 landed as pull request #178.
- #175 is pull request #179, green and waiting for a person to merge it.
- Revision 5 proposes an edit to #174, not yet applied.
- Eight open issues still parse zero acceptance criteria: #122, #104, #101, #73, #68, #67, #64 and #61. Editing them needs a person's separate approval.

## Open calls

Calls 16 to 19 of section 10 of the report are open.

- Call 16: whose weekly limit pays for background work, and how much.
- Call 17: who signs off background output.
- Call 18: whether background runs are read-only or may write code.
- Call 19: whether to run the dogfood work through the supervising agent now, in which mode and at what concurrency.

## Next steps

1. Merge pull request #179 once reviewed.
2. Answer calls 16 to 19.
3. File the next batch from section 9 of the report in the order of section 9.1: A6, P1, P5, R1, R4 and Q1 first.
4. A dashboard study of the kit's dashboard against this repo's web app is in progress. Its report will add draft issues numbered D-1 onward.
5. Dogfood on an isolated second stack, after the bring-up work and the dogfood guide (slice A4).

## Notes

- The validation tool's background service was restarted on 2026-12-30 so that it matches the current command line. Restart it again if a run fails with a method-not-found error about closing issue refs.
