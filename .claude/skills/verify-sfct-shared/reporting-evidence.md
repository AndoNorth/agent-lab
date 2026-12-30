# Reporting evidence

Proof that only exists on the machine that ran the verifier is not proof for a reviewer.
Every `verify-sfct-<domain>` skill points here for how its evidence reaches the pull request.
Write the report after the run, from the files the run kept under `$SFCT_VERIFY_EVIDENCE_DIR`.
The PR title and body follow the `pr-format` skill.
The evidence goes in the body: in `## Test plan` on a plain PR, and in `## Validation` on the pipeline path (see below).

## The one rule

Nothing in the pull request may be a reference to something local.
Anything in the PR must open for someone with no access to this workspace: not the machine, the worktree, the stack or the evidence directory that did the work.
The PR carries the content itself, and every link in it points at something the reviewer can open.
A local path may appear only as a label for a snippet that is also pasted, never as the evidence.
A table cell in the Evidence column is evidence too: it embeds the image or pastes the lines, and never just names a file.
The rule holds on both delivery paths, and for text the pipeline generated as much as for text the worker wrote.

| Evidence | Put this in the PR | Never this |
| --- | --- | --- |
| Command results | A fenced snippet of the actual console output: the verdict line plus the relevant lines, trimmed with an explicit `[... N lines omitted]` marker | `see .verify-evidence/ports/latest`, or a bare "tests pass" |
| Errors | The exact message text, quoted | A paraphrase, or a path to a log |
| API facts | The JSON the product returned, trimmed to the fields that prove the claim, with the request that produced it | `the run state is in data/run-final.json` |
| Screenshots | Embedded inline through a link that opens for a reviewer: the pipeline's own `user-attachments` image, or a published commit-pinned image link | `see screenshot at <path>` |
| Code | A permalink to a commit SHA and line range: `https://github.com/<owner>/<repo>/blob/<full-sha>/<path>#L<start>-L<end>` | A branch name (branches move) or a bare file path |

Screenshots are an expectation of the `verify-sfct-web` and `verify-sfct-dispatch` domains, which drive the run page in a browser.
The push hook (`scripts/verify-owed.sh`) stops a branch whose web or dispatch run kept no PNG.
Every other domain proves its claim with pasted output, JSON or a permalink, and none needs an image.

## Who owns the body

`pr-format` has the same first table.
Read the delivery path first, because it decides who writes what, and when.

| | Plain PR (no pipeline) | Full no-mistakes pipeline |
| --- | --- | --- |
| Body | The worker writes it to `pr-format` and may edit it at any time | The pipeline writes it and rewrites it on every PR step; the worker adds one `## Validation` section after checks pass |
| Evidence | In `## Test plan` | In `## Validation`, the authoritative record |
| Screenshots | The worker publishes them with `publish-evidence.sh` | The pipeline uploads its own; the worker reuses those links and publishes only a screenshot the generated body lacks |
| Title | The worker, in the `pr-format` form, with no PR number | The worker, in the `pr-format` form, with no PR number |

Evidence goes in the body and never in a comment.
A squash merge takes its message from the PR title and body, so a comment is lost from history, and a comment and a body can disagree about which run is the newest.
The body is the one record.
Do not post an evidence comment, and if the generated text names a local file, fix it in `## Validation`, not in a comment.

On the pipeline path the body has a different owner at each point:

| Point | Who owns the body |
| --- | --- |
| Before the first push | Nobody: there is no PR yet |
| While a run is active | The pipeline. The worker does not edit the body |
| After `checks-passed`, before the edit | The pipeline: its generated sections are final |
| The finalization edit | The worker, one edit that adds `## Validation` below the generated sections and touches nothing else |
| After the edit, with nothing pushed | The body is final, and it is the squash commit message |
| After any later push (a follow-up commit, a conflict re-push by the CI monitor, `rerun`) | The pipeline again: assume `## Validation` is gone, and repeat the pass |

- Never edit or reflow a generated section (Intent, What Changed, Risk Assessment, Testing, Pipeline, Issues), and never touch the attestation comment.
- The title is always the worker's job: the pipeline does not write it.
  Set it in the `pr-format` form when the PR is created; it carries no PR number.
- Do not push after the finalization edit.
  If a push is needed, make it, wait for `checks-passed` again, and run the pass again from the start.
- Before you report done, and again before the merge step, read the live body and confirm it still holds `## Validation`.
  The CI monitor keeps watching after checks pass and can republish the branch, so the check is part of the hand-off and is not a one-time step.

## The finalization pass

This is for the pipeline path.
The plain path needs no pass: its body is already yours, and its evidence already sits in `## Test plan`.

1. Run the domains you need, read their verdicts, and wait until the pipeline reports `checks-passed`.
2. Read the live body as raw text, into a scratch directory outside the worktree:
   `gh-axi api /repos/<owner>/<repo>/pulls/<n> --jq .body --full > body.md`.
   Without `--full` the output stops at about 4,000 bytes, and `gh-axi pr view` reformats the body, so neither is the source for the edit.
3. Write the section into its own file, `validation.md`, starting with the heading `## Validation`:
   - One line with the full commit SHA the checks ran on.
   - The checklist of `## Test plan` below, one checked line per domain with the command and its verdict.
   - One folded `<details>` per domain with the proof, as in Layout below.
   - What was not exercised, and why.
4. Lint the section, not the whole body: `check-mr-body.sh validation.md`.
   The generated text can name `~/.no-mistakes/...` paths, which the checker would flag and which you must not edit, so the lint covers only what you wrote.
   Read the generated Testing section yourself and move anything it only names (a file, a path) into the section as pasted lines or an embedded image.
5. Append: `{ cat body.md; printf '\n'; cat validation.md; } > final.md`.
   Confirm the generated text is byte for byte unchanged: `cmp -n "$(wc -c < body.md)" body.md final.md`.
   If the live body already holds a `## Validation` section (a body that was not regenerated), replace that section and never add a second.
6. Make the one edit: `gh-axi pr edit <n> --body-file final.md`.
7. Fetch it back with `gh-axi pr view <n> --full` and check the generated sections are unchanged, exactly one `no-mistakes-pipeline-attestation` marker remains, `## Validation` is there, and its images and links open.
   Then run `check-mr-body.sh --title "<title>"` on the title.

Two traps for the section:

- Never paste a generated body, or any text that carries a `no-mistakes-pipeline-attestation` comment, into it.
  The body must hold exactly one marker, the run's own, and `check-mr-body.sh` fails a file that contains one.
- Screenshots: reuse the `user-attachments` image links the generated Testing section already embeds, and do not upload a second copy.
  If the web domain ran and the generated body lacks a screenshot you need, publish just that one with `publish-evidence.sh` (it never touches the code branch, so it is not a push) and embed it in `## Validation`.

## What is established about no-mistakes and the body

The rules above rest on these facts, and on nothing else.

Established, from the no-mistakes documentation (`reference/pipeline-steps.md`, `reference/repo-config.md` and the `pr-publication-safety` notes of its repository, v1.84.0 installed here) and from the edit histories of merged PRs #39, #40, #44 and #48:

- With no `pr.template`, the PR step "exclusively owns the complete branch-scope description" and regenerates Intent, What Changed, Risk Assessment, Testing and Pipeline from the recorded steps on every update of an existing PR.
  This repository sets no `pr.template` and has no `.no-mistakes.yaml`.
  The documentation protects text the pipeline did not write only in template mode, around a delimited generated appendix, so there is no protection to rely on here.
- A push that is not followed by a PR step (the pre-push and CI-repair restamps) rewrites only the attestation in the live body and keeps the rest.
  A re-push that revalidates from Review, as after a merge conflict, runs the PR step again.
- The pipeline's body edits are whole-body rewrites: each run's Testing section replaced the previous run's, in #40 (12:43, then 13:28 on 19 October) and in #48 (19:20 and 19:44 on 19 October, then 11:02 on 20 October).
- `Require no-mistakes` checks the signature line and binds the first attestation marker in the raw body to the head SHA, and it reruns on a body edit.
  Text added below the Pipeline section leaves both alone, so the edit is expected to pass.
  A second marker in the body is a documented hazard.
- A hand edit of the body between pipeline writes is kept until the next PR step: #40 carries a worker's Summary, Known limits and Test plan, added at 13:35 after its last pipeline write and kept to the merge.

Not established:

- Whether an added section survives a PR step in the default mode.
  The documentation implies it does not, and no merged PR shows a hand-added section followed by a later PR step, so it has never been observed either way.
  The rules assume it does not survive, and the pass is cheap to repeat, so the assumption costs nothing if it is wrong.
- When the CI monitor will republish.
  It depends on another PR merging first, so the hand-off check above is the only guard.
- Whether an edit in the instant between the pipeline's read and write of the body is lost.
  The documentation says only that template mode is not atomic, and says nothing about the default mode.
  Do not edit while a run is active.

No throwaway PR was opened to settle these, and nothing was pushed to no-mistakes to test them.

## Layout

The `## Test plan` section of `pr-format` (plain PR), and the body of `## Validation` (pipeline path), is a checklist of what was actually verified.
Each domain you ran is one checked line that names the command and its verdict:

```markdown
## Test plan

- [x] `run.sh ports`: `run: ports PASS`, 22 checks
- [x] `run.sh web both`: `run: web PASS` for Playwright and for chrome-devtools-axi, 10 screenshots
- [ ] `run.sh sandbox`: not run, this machine has no GPU (see below)
```

After the checklist, one folded `<details><summary>` block per domain holds the proof:

- The images, inline, each with a one-line caption saying what it shows (web only, see the one rule).
- Measured data in a fenced block: the `CHECK` lines of a transcript, the run's state as the API reports it.
  Quote the observed values, not a summary of them.
- The line of the run, `run: <domain> PASS - evidence in <dir>`, with the directory replaced by the domain name.

Say plainly what was not exercised, and why.
Pick the few screenshots that show each claim.
The evidence branch stays small, and a reviewer reads a handful of images, not a folder.

## Order of work (plain PR)

1. Finish the code and the verifier changes and commit them.
2. Run the domains you need and read their verdicts.
   A `FAIL` is reported as a failure with its message, never dropped.
3. Publish the screenshots and small logs (below) once the code branch is pushed.
   A link into a commit that is not on the remote is a dead link.
4. Write the body, run `scripts/check-mr-body.sh <body-file>`, fix what it reports, and open or edit the PR.
5. Fetch the PR back and check the links (see Check it).

On the pipeline path the finalization pass replaces steps 3 to 5, and `publish-evidence.sh` is used only as described there.

## Publish

```bash
S=.claude/skills/verify-sfct-shared/scripts
$S/publish-evidence.sh --evidence-dir "$SFCT_VERIFY_EVIDENCE_DIR" \
  "$SFCT_VERIFY_EVIDENCE_DIR/web/<run-id>/screenshots/03-plan-gate.png" \
  "$SFCT_VERIFY_EVIDENCE_DIR/web/<run-id>/transcript.log"
```

It copies the files to the orphan branch `verify-evidence` on origin under `<code-branch>/<path inside the evidence directory>`, in one new commit, and prints one line per file: the relative path, a tab, and the markdown to paste.
Image links look like `https://github.com/<owner>/<repo>/blob/<commit-sha>/<path>?raw=true`.
They pin the evidence commit, so they keep resolving after later runs.

What the script guarantees:

- It refuses any file outside the evidence directory, including through a symlink.
- Only screenshots (png, jpg, jpeg, gif, webp) and small text (log, txt, json, md) are published.
  Traces, videos and anything over 10 MiB are skipped with a message.
- It replaces the home directory with `~` in text files, and scans what it publishes with `gitleaks` when that is installed.
- It never touches the working tree, the code branch or the default branch, and never forces a push.
  It appends to the evidence branch and refuses a branch that lacks the `.verify-evidence` marker.
- Published evidence is immutable: publishing identical content again does nothing, and different content at the same path is refused.
  A new run has a new run id, so a rerun publishes new paths.

`--dry-run` lists what would be published and pushes nothing.
Publishing writes to origin, so do it only when you are about to open or update the PR, and never for a run that holds anything you would not show a reviewer.
If publishing fails (no push access, a non-GitHub remote), say so in the PR and paste the content that could not be linked.
Do not leave a dead link and do not substitute a local path.

## Size, folding and redaction

- Keep long output inside folded `<details>` blocks.
- GitHub rejects a PR body over about 65,000 characters, and the generated sections already use most of the budget the pipeline allows itself (63,488 bytes).
  Trim `## Validation` with explicit omission markers (`[... 120 lines omitted]`) so the whole body stays under the limit.
  Never trim silently, and never trim a generated section to make room.
- The evidence is already redacted: `scripts/secrets.sh` replaces every secret value, and a run fails when one is left.
  Do not paste an env file, a token or a query string, and replace a home directory with `~`.

## Check the draft

```bash
$S/check-mr-body.sh <body-file>
$S/check-mr-body.sh --title "<pr title>"
```

`--title` runs `python/title_check.py` and fails (exit 1) naming each way the title is outside the commit convention.
The body check also fails when a table row names a local file such as `pw-run.log` or `03-plan-gate.png` outside a link or image.
On a plain PR, run both before you create the PR.
On the pipeline path, run the body check on `validation.md` and the title check on the title.
It fails (exit 1, one `file:line: reason` per hit) when the draft contains a local absolute path, any reference to `.verify-evidence`, a pipeline attestation marker, a GitHub `blob`, `tree` or `blame` link that uses a branch name instead of a 40-character commit SHA, an image that is not an `https` link, a table row that names a file as its evidence, a URL with a query string (other than `?raw=true`), something that looks like a secret, or a body over 65,000 characters.
`check-mr-body.sh --self-test` proves the checker still catches each of those.
Passing the check does not prove the report is good: it cannot see a missing snippet or a paraphrased error, so read the draft against the table above.

## Check it

After editing the PR, fetch it back and confirm it is the draft you checked:

```bash
gh-axi pr view <n> --full
```

Then check that the published bytes are the screenshot you chose: for each evidence link, the file at that commit has the `sha` that `git hash-object <local file>` prints.
In a private repository the image links render for a viewer who is logged in to GitHub with access, and that last step cannot be checked from a script.
Say so in your report instead of claiming the images were seen rendering.
