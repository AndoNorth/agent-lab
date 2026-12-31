# A ticket by someone outside the repo

## Sub-features

- On the GitHub tracker, an issue whose author is not the repo's owner, a member or a collaborator shows its reason on Home ("Opened by <login>, who is not the repository owner, a member or a collaborator, ...") and a Refused badge instead of Ready.
- Its radio is disabled, so it cannot be picked; a collaborator's issue and the seeded issues stay selectable.
- Starting it through `POST /webhook/runs` answers 403 `ticket_refused` with the same reason, and no run is created.

## How to get to it (user POV)

Open Home on the mock GitHub profile after the mock has an issue by a stranger (`POST /_admin/github/issue`, which the journey does).

## Driving it with Playwright

`verify.spec.ts`, "A ticket by someone outside the repo". It skips on a JIRA tracker and on any tracker that is not GitHub.
