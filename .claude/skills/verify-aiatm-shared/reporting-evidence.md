# Reporting evidence

Proof that only exists on the machine that ran the verifier is not proof for a reviewer.
Every `verify-aiatm-<domain>` skill points here for how its evidence reaches the pull request.
Write the report after the run, from the files the run kept under `$AIATM_VERIFY_EVIDENCE_DIR`.
The PR title and body follow the `pr-format` skill, and the evidence goes in its `## Test plan` section.

## Who owns the body

`pr-format` has the same table.
Read the delivery path first, because it decides who writes what.

| | Plain PR (no pipeline) | Full no-mistakes pipeline |
| --- | --- | --- |
| Body | The worker writes it to `pr-format` | The pipeline writes it (Intent, What Changed, Risk Assessment, Testing, Pipeline) |
| Screenshots | The worker publishes them with `publish-evidence.sh` | The pipeline uploads its own |
| Title bracket `[#PR,#issue]` | The worker sets it once the PR number exists | The worker sets it once the PR number exists |

- On the pipeline path, do not run `publish-evidence.sh` and do not hand-edit the generated sections.
  Publishing too leaves each screenshot in the PR twice, and a Summary and Test plan stacked on the generated body leaves two bodies.
  The rest of this file (Publish, Layout, Order of work) is for the plain PR path.
- The one rule below holds on both paths.
  A generated evidence table complies when each Evidence cell embeds an image or quotes the observed lines, as the pipeline's `user-attachments` image links do.
  A cell that names a local file (`pw-run.log`, `screenshot 15-x.png`) or a local path (`~/.no-mistakes/evidence/...`) does not comply.
  Do not edit the generated text: add a PR comment that pastes the log lines and embeds the images, and say in the report that the generated table named a local file.
- The title bracket is never the pipeline's job: set it with `gh-axi pr edit <n> --title` as soon as the PR number exists.

## The one rule

Nothing in the pull request may be a reference to something local.
The reviewer may have no access to the machine, the worktree, the stack or the evidence directory that did the work.
The PR carries the content itself, and every link in it points at something the reviewer can open.
A local path may appear only as a label for a snippet that is also pasted, never as the evidence.
A table cell in the Evidence column is evidence too: it embeds the image or pastes the lines, and never just names a file.

| Evidence | Put this in the PR | Never this |
| --- | --- | --- |
| Command results | A fenced snippet of the actual console output: the verdict line plus the relevant lines, trimmed with an explicit `[... N lines omitted]` marker | `see .verify-evidence/ports/latest`, or a bare "tests pass" |
| Errors | The exact message text, quoted | A paraphrase, or a path to a log |
| API facts | The JSON the product returned, trimmed to the fields that prove the claim, with the request that produced it | `the run state is in data/run-final.json` |
| Screenshots | Embedded inline through the published commit-pinned image links | `see screenshot at <path>` |
| Code | A permalink to a commit SHA and line range: `https://github.com/<owner>/<repo>/blob/<full-sha>/<path>#L<start>-L<end>` | A branch name (branches move) or a bare file path |

## Layout

The `## Test plan` section of `pr-format` is a checklist of what was actually verified.
Each domain you ran is one checked line that names the command and its verdict:

```markdown
## Test plan

- [x] `run.sh ports`: `run: ports PASS`, 22 checks
- [x] `run.sh web both`: `run: web PASS` for Playwright and for chrome-devtools-axi, 10 screenshots
- [ ] `run.sh sandbox`: not run, this machine has no GPU (see below)
```

After the checklist, one folded `<details><summary>` block per domain holds the proof:

- The images, inline, each with a one-line caption saying what it shows.
- Measured data in a fenced block: the `CHECK` lines of a transcript, the run's state as the API reports it.
  Quote the observed values, not a summary of them.
- The line of the run, `run: <domain> PASS - evidence in <dir>`, with the directory replaced by the domain name.

Say plainly what was not exercised, and why.
Pick the few screenshots that show each claim.
The evidence branch stays small, and a reviewer reads a handful of images, not a folder.

## Order of work

1. Finish the code and the verifier changes and commit them.
2. Run the domains you need and read their verdicts.
   A `FAIL` is reported as a failure with its message, never dropped.
3. Publish the screenshots and small logs (below) once the code branch is pushed.
   A link into a commit that is not on the remote is a dead link.
4. Write the body, run `scripts/check-mr-body.sh <body-file>`, fix what it reports, and open or edit the PR.
5. Fetch the PR back and check the links (see Check it).

## Publish

```bash
S=.claude/skills/verify-aiatm-shared/scripts
$S/publish-evidence.sh --evidence-dir "$AIATM_VERIFY_EVIDENCE_DIR" \
  "$AIATM_VERIFY_EVIDENCE_DIR/web/<run-id>/screenshots/03-plan-gate.png" \
  "$AIATM_VERIFY_EVIDENCE_DIR/web/<run-id>/transcript.log"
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
- GitHub rejects a PR body over about 65,000 characters.
  Trim with explicit omission markers (`[... 120 lines omitted]`), and move the largest blocks to a PR comment.
  Never trim silently.
- The evidence is already redacted: `scripts/secrets.sh` replaces every secret value, and a run fails when one is left.
  Do not paste an env file, a token or a query string, and replace a home directory with `~`.

## Check the draft

```bash
$S/check-mr-body.sh <body-file>
$S/check-mr-body.sh --title "<pr title>"
```

`--title` fails (exit 1) when the title lacks the `[#PR,#issue]` bracket (or `[no-issue]`).
The body check also fails when a table row names a local file such as `pw-run.log` or `03-plan-gate.png` outside a link or image.
On a plain PR, run both after the PR number exists.
It fails (exit 1, one `file:line: reason` per hit) when the draft contains a local absolute path, any reference to `.verify-evidence`, a GitHub `blob`, `tree` or `blame` link that uses a branch name instead of a 40-character commit SHA, an image that is not an `https` link, a table row that names a file as its evidence, a URL with a query string (other than `?raw=true`), something that looks like a secret, or a body over 65,000 characters.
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
