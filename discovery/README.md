# Discovery: which other PHPUnit repos to scan

Finding new repositories for the flaky-test pipeline (user request, 2026-12-03). Status of each candidate lives on the private
board (PROTOCOL.md section 0; its title: KNOWLEDGE.md "This analysis"), tab "Repos", collection `data/flaky/repos`, next to the
fix records: one source of truth (user decision 2026-12-04). This file holds the method: the pool, the 90-day check, the setup
of a stack; never write session ids or artifact URLs here. The older artifact "PHPUnit repos to scan" is retired: don't
write to it.

## 1. Candidate pool
- Sources: the top 500 Packagist dependents by downloads of `phpunit/phpunit` and of `symfony/phpunit-bridge`
  (`https://packagist.org/packages/<pkg>/dependents.json?order_by=downloads&page=N`, 100 per page, 5 pages max), plus GitHub's
  100 most-starred PHP repos pushed in the last three months (`gh api -X GET search/repositories`).
- Keep the repos with `phpunit/phpunit` or `symfony/phpunit-bridge` in the root `composer.json` (Pest-only projects are out: the
  scanner can't read Pest output).
- Contributors = distinct commit-author emails on the default branch, bots excluded, from a commits-only clone
  (`git clone --bare --filter=tree:0`; `git log --format=%aE | sort -fu`). People with several emails count more than once;
  squash-merge co-authors are missed. Workflows = files in `.github/workflows`.
- The board's repo section lists the top 25 by stars and the top 25 by contributors plus the repos the analysis already
  works on. The Repos tab links the Candidates site to the Fixes tab: one table of the followed repos (`tracked`, `partial`,
  and `scan` once scanned, the only one with a label: To set up) with the times of the last scan, triage and full analysis (one icon each), the number of pending
  candidates (`pipe.pending`) and the Fixes chip (in progress / ready to open / open / waiting on the user / merged), the most fixes first, then the most pending candidates, then by name; then one collapsible list per status for the others, sorted by stars: tbd (open,
  shown only when not empty), to scan (open: `scan` with no `pipe` yet), to check, checked: no, not scannable, not interested. A list says what its status means once open. On a phone, rows are compact cards: three lines for a followed repo, its summary folded.
- The analysis records its pool snapshot (date, counts, extra repos) in its own `discovery/RESULTS.md`, not in this file
  (section 6).

## 2. Board data (`data/flaky/repos`)
One document per repository, id `<owner>~<repo>` (e.g. `laravel~framework`):
`{repo, desc, stars, contrib, wf, runner, rs?, rc?, status, summary?, detail, stack?, fork?, pipe?, triaged_on?, analysed_on?, decision?, decision_at?, hold_at?, hold_reason?, updated_at, updated_by}`.
- **Sessions write** `status`, `summary`, `detail`, `stack`, `fork`, `pipe`, `triaged_on`, `analysed_on`, `updated_at`, `updated_by` (always `update` with `ifVersion` after a
  `db_get`; never `set` an existing document, it would drop the user's decision). `updated_at`: from the clock (PROTOCOL.md section 0, **Times**). `detail` is one paragraph: date, verdict,
  evidence with run ids; `summary` is its one-sentence form, the only text shown until a click (a phone folds it on a followed repo). `pipe` = `{to_classify, candidates, alerts, pending, at, scanned_at?}`, `triaged_on`, `analysed_on` and what a summary may say: `flaky-scan/README.md`, "The repository's board document". `updated_by` = role, never a session id. `stack` = its short name in `KNOWLEDGE.md` "This analysis", **Stacks** (section 5.1); `fork` = `<fork account>/<repo>-fork` once it exists (section 5.1; the fork account: `KNOWLEDGE.md` "This analysis").
- **The user writes** `decision` (`to-check` | `not-interested`; absent = tbd) and `decision_at` from the page. Read-only for
  sessions. Only an `unchecked` repo shows it. Also `hold_at` (UTC time; empty or absent = not on hold) and `hold_reason` (private,
  may be empty), from the buttons of a followed repo. What a hold does, and what sessions do with it:
  `flaky-scan/README.md`, "Repositories on hold".
- **Who updates a repo document:** the session that changes the repo's state, in the same step. A first check: `status`, `detail`, `stack` (verdict). A stack's setup: `fork`, then `status: tracked`. `/flaky-scan`: `pipe`, `triaged_on`, `analysed_on`, `summary` and `detail` (`flaky-scan/README.md`, "The repository's board document"). The board refresh: `pipe`, which a claim, a closing or a release changes, and the two dates when a scan left nothing open. The fixer whose fix reaches a final state while it still runs: `summary` and `detail`; otherwise the refresh lists the document as `summary to check`. A single-fix repo keeps `status: partial`; its `detail` gives the fix's final state. A stack the user closes gets `status: no` and a `detail` that says when and why. The user: `decision`, `hold_at` and `hold_reason`, on the page.
- Several writers share one repo document, unlike fix records (`PROTOCOL.md` section 0, **Write**): each writes only its own fields, always with `update` and `ifVersion`, never `set`.
- **Backstop:** `/flaky-kb-board-refresh` rewrites the `pipe` and the dates of each repo document that lags, and lists the documents that look stale otherwise; the owner above fixes those.
- **Nothing else is stored.** The page computes, from `data/flaky/fixes`, the number of fix records of this `repo` per stage
  color (the Fixes chip). It holds no prompt.
- New repo (outside the snapshot): `set` it once with the static fields and `status: unchecked`.

| `status` | meaning |
|---|---|
| `tracked` | an active stack: a fork, a checklist, a row in `KNOWLEDGE.md` "This analysis", **Stacks** |
| `scan` | the 90-day check found 3 or more distinct flaky tests or causes, or re-runs that pass in logs that name no test: worth a full scan. Once scanned, it waits for the user's decision to set up a stack |
| `partial` | no stack, fixed one by one: 1 or 2 distinct flaky tests or causes (single-fix handoff), or more when the user chose single fixes |
| `no` | failures are infrastructure or deterministic, or the logs expire before they can be read |
| `excluded` | not scannable: skeleton, rewritten history, CI on neither GitHub Actions nor a GitLab the scanner reads |
| `unchecked` | no check yet: the page groups it by the user's decision, with a button to move it |

## 3. The 90-day check (read-only)
The question: does the repo's GitHub Actions CI have flaky tests? Run it whole on one side (`PROTOCOL.md` section 0,
"Starting sessions"): locally as in 3.1, or in the cloud as in 3.2. On both sides:
- **Window:** the 90 days before today. **Read-only:** no push, comment, fork or change upstream.
- **A re-run counts only when an earlier attempt really failed** (conclusion `failure` or `timed_out`). Many runs with
  `run_attempt` > 1 only waited for a maintainer's approval (attempt 1 `action_required`, no job): of one repo's
  192 runs green after a re-run, 61 had failed first; of another's 23, one (2026-12-19).
- **A flaky test or cause** failed, then passed on a re-run of the same commit, or failed on at least 2 different commits with
  unrelated changes, outside a period when the branch was simply broken. Without a `composer.lock`, compare the dependency
  versions of the two attempts: a fixed dependency also turns a re-run green. Only test jobs count, not static analysis.
- **Logs that name no test** (a custom runner, a cut tail) give no `no`: say so in `detail`.
- Verdict: section 2's table. Write it on the board as soon as it is reached, repo by repo.

### 3.1 Local
One session for all the repos of a batch (Sonnet, medium), one repo after another: they share one API quota. No analyst,
no cloud session: `gh` reads the logs (`LOCAL.md` section 1). For each repo:
1. List the workflows that run PHPUnit and the events they ran on in the window. Read one failed log per workflow: does it
   name its tests in a form the scanner parses (`flaky-scan/README.md`)? If not, look for a parser option before scanning.
2. Create `<kb>/flaky-scan/.cache/first-check/<name>/scan.json` in the analysis checkout itself, not in the session's worktree:
   it is git-ignored, outlives the worktree and never reaches the board. Start from a scanned stack's `scan.json`: `repo`,
   `workflows`, `events` (all those of step 1), `maintained_branches`, `parser`; no `since` or `until`.
3. From the session's worktree, in the background, output to a file:
   `python3 flaky-scan/flaky_scan.py --dir <that directory, absolute> scan --since <since> --until <until>`. It is the normal scan
   recipe: never replace it by a partial `collect`, since without the list of green runs a branch that stayed broken is
   classed as flaky. It resumes after an interruption and waits for the API quota.
4. `… --dir <that directory> extract`, then read the extracts of the strongest `flaky` entries and of the jobs that name no
   test, never whole logs or the whole backlog. For each test kept: the rules above, the run ids read again with `gh api`, and
   the test on the default branch (still there, not fixed since).
5. Write the repo document (section 2; `summary` too) as section 5 says. `detail` says what was not read; a
   re-run that still failed is scanned for its last attempt only.

After a `scan` verdict, the setup session moves the directory to `flaky-scan/<name>/` in its worktree and commits its inputs
(`cache/` stays git-ignored): the next `scan` continues from its `until`. After any other verdict, delete the directory once the
user has read the result.

### 3.2 Cloud
Moved to `CLOUD.md` section 8 (unmaintained).

## 4. Analyst
Cloud only: `CLOUD.md` section 8. Locally, the session of section 3.1 does this work itself.

## 5. What a check leaves
No handover document (user decision, 2026-12-25). The repository's board document says it all: `status` and `summary`, and in `detail`, one paragraph in this order: the
verdict and who decided it; the evidence (window, totals, each flaky test with run ids and error line, what was not read); what a setup needs (PHP extensions, services, a
rule of the upstream that weighs on fixes); the open questions. The candidates themselves are in the scan (`flaky-scan/<name>/`), as causes.

Then: status `scan`, the user decides on a stack (section 5.1), and `/flaky-next` lists its causes under "needs a stack first" until then; `partial`, its one or two causes are fixed
one by one, after the same setup; `no`, nothing.

### 5.1 Setting up a stack
Done by the first session that works on the repository, on the user's request in their own words (a fix ticked in `/flaky-next`, "set up a stack for …"), before any other step. This
file alone is not a request.

Names: upstream `<owner>/<repo>`, fork `<fork account>/<repo>-fork` (`KNOWLEDGE.md` "This analysis"): the upstream's repository name, not the stack or owner (user rule, 2026-12-04;
e.g. laravel stack → `framework-fork`). Collision (that name exists with another parent): the user picks the name, e.g. `<owner>-<repo>-fork`. In the cloud, more steps: `CLOUD.md` section 8.

1. **Fork check:** `gh api repos/<fork account>/<repo>-fork --jq '[.full_name, .parent.full_name]'`; its parent must be `<owner>/<repo>` (names compare case-insensitively). A different
   parent: stop and tell the user.
2. **No fork.** Never create one from a session, except a local one when `KNOWLEDGE.md` "This analysis", key **Approvals**,
   allows it, within the limits written there:
   - **When:** only once a reviewed fix is ready to push. Until then, work in a clone of the upstream; a rejected or
     already-fixed case then leaves no empty fork.
   - **Before:** `<fork account>/<repo>-fork` does not exist, and the account has no fork of `<owner>/<repo>` under another
     name: `gh repo list <fork account> --fork --limit 1000 --json nameWithOwner,parent --jq '.[] | select((.parent.owner.login
     + "/" + .parent.name | ascii_downcase) == ("<owner>/<repo>" | ascii_downcase)) | .nameWithOwner'` prints nothing.
     Otherwise stop and ask the user.
   - **Create:** `gh repo fork <owner>/<repo> --fork-name <repo>-fork --default-branch-only --clone=false`, then the parent
     check of step 1. Tell the user, and record it (step 6).
   - A refused command: don't retry or work around it, give the link below.

   In every other case, give the link and stop. Reply, values filled in:
   > Fork needed: open https://github.com/<owner>/<repo>/fork, Owner `<fork account>`, Repository name `<repo>-fork`, keep "Copy the
   > `<default branch>` branch only" checked, then "Create fork". Tell me when it's done.

   An account holds one fork per repository network: if GitHub says `<fork account>` already has one, name it to the user (rename it
   to `<repo>-fork` in its Settings, or delete it). The link carries no query parameters: pre-filling the fork form from the
   URL is untested.
3. **Clone** next to the analysis checkout, with its `upstream` remote and git identity (`LOCAL.md` section 2), and the extensions and services the tests need in the analysis's test
   runner. When step 2 leaves the fork for later, clone the upstream (`git clone -o upstream …`), add the future fork's URL as `origin`, and go on.
4. **Checklist** (`KNOWLEDGE.md` key **Checklist**): the upstream's rules for a pull request, every one with its source and the date it was read.
5. **Record it:** the stack's row in `KNOWLEDGE.md` "This analysis", **Stacks** (short name, base, fork, record-id prefix, directories); `"stack"` in its `scan.json`, which makes `/flaky-next`
   offer its causes; on the board, `stack`, `fork` once it exists, `status: tracked` (or `partial`: single fixes), and `summary` and `detail` when they said the stack was not set up.

## 6. Results
Each analysis keeps its pool snapshot in `discovery/RESULTS.md`, an analysis file outside `METHOD-PATHS`. Per-repo outcomes
(status, handoff) are only on the board, `data/flaky/repos` (section 2).
