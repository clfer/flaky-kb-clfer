# Flaky-test protocol

How sessions find, fix, review and record flaky tests, whatever the target repository. This file belongs to the
method: the `METHOD-PATHS` header says where its files are edited and how an analysis repository takes them.

An analysis repository adds what is its own:
- `KNOWLEDGE.md`, with two lists of **keys** the method relies on. Method files write `KNOWLEDGE.md` key **Patterns**
  or `KNOWLEDGE.md` "This analysis", key **Test runner**, never a section number or a file name of the analysis, so each
  analysis lays out its files as it likes, but for the pattern rows: the scanner reads them in section 6 of `KNOWLEDGE.md`
  and in section 1 of each `targets/<stack>/PATTERNS.md`, nowhere else. Taking the method checks both lists
  (`METHOD-PATHS` header).
  - The table "Where things are" says where each of these keys lives: **Cloud facts** (what cloud sessions reach),
    **Windows repro** (CI repro on a fork), **Conventions** (how a target marks flaky tests, its branch rules), **Test
    runs** (commands, exclusions), **PR text** (footer, draft or not), **Patterns** (the targets' rows), **Lessons**,
    **Fix log**, **Checklist** (the upstream's PR rules, one file per stack), **Environment file** (a stack's cloud
    environment).
  - The section "This analysis" holds one setting per key: **Board** (the status board's title), **Stacks** (each
    stack's short name, upstream, base, fork, record-id prefix and state directories, the directories a stack shares,
    the default target), **Fork account and defaults**, **Method** (the method repository and the command that takes
    it), **Analysis checkout** (`<kb>`: where the analysis is checked out, as seen from a fork clone), **Environments**
    (cloud), **Approvals** (what the user approved in advance: exceptions to
    `CLOUD.md` section 2, creating a fork from a local session, `discovery/README.md` section 5.1), **Commit identity**, **Commit trailer**,
    **Force-push**, **Test runner**, **Review worktree**, **Pre-fix gate**, **Trials** (only in an analysis that
    tries method changes, `METHOD-PATHS` header), **Bots to ignore**,
    **Token use** (GitLab only: what may be read with the user's token),
    **Candidates page** (the address of the public Candidates site, `board/README.md`
    section 3), **Nightly scan** (the workflow and what it leaves out, or none), **Morning run**, **Examples of PROTOCOL.md rules**, **Examples of PATTERNS.md rows**.
- One state directory per target under `flaky-scan/` (`scan.json`, scan inputs, `manual.json`, `causes.json`), its
  checklist and environment file, its `repro/<slug>/` notes and the selftest cases it builds from
  its own CI logs (`flaky-scan/selftest-analysis/`, `flaky-scan/README.md` "selftest"), and, for the Candidates site,
  `.github/workflows/pages.yml`, `flaky-scan/pull-requests.json`, `flaky-scan/fix-states.json` and `flaky-scan/site.json` (`board/README.md` section 3).

"Section 0" means this file; "section 1", in older texts, is now `FIXER.md`. What applies to one kind of session only is apart: `LOCAL.md` for a session on a
laptop. `CLOUD.md` is for cloud sessions (claude.ai/code): unmaintained since 2026-12-25, a local session never reads it.

**Who does what** (user decision, 2026-12-25: no coordinator session. In the measured baseline, coordinators and orchestrators cost 25% of all
spend, mostly woken by other sessions' notifications; the state is on the board and on `main`, so commands that end do their work):
| role | started by | reads | does |
|---|---|---|---|
| nightly scan | a workflow, no AI | — | scans, commits, rebuilds the public site (`flaky-scan/README.md`, "Nightly scan") |
| morning run | a scheduled task, a fresh session each day | its skill, this file | `/flaky-kb-board-refresh --morning`: stages, closing, diagnoses, cleanup, what needs the user |
| triage and analysis | the user, `/flaky-scan` | its skill, this file, `flaky-scan/README.md` | new failures sorted, causes written; the repository's board document |
| picks | the user, `/flaky-next` | its skill | the gate, the record, the claim, one fixer session per ticked cause |
| fixer | `/flaky-next`, or a prompt copied from the site | this file, `FIXER.md`, `LOCAL.md`, `KNOWLEDGE.md`, its stack's files | one fix, from triage to `green`, its reviewer included; the first fixer of a stack writes its checklist |
| reviewer | the fixer | `.claude/agents/flaky-reviewer.md` | one independent verdict |
| **the user** | | the board | ticks the picks, reads the review page and opens the pull request, answers intent questions and maintainers |

## 0. Rules for every session
### The board
Status lives on the analysis's private status board, never in git: the artifact `KNOWLEDGE.md` "This analysis" names. Find it with the board tools, or ask the user.
- **Board tools:** whichever set of artifact tools the session has: check its tool list once, since the set depends on the surface and its version, not on the rules here. The board is a database of documents (`data/flaky/<collection>/<id>`, each with a `version`); every rule below names an action, `get`, `query`, `list`, `update` (`set`, `batch`) or `str_replace`, that both sets take. A session with neither (Claude Code's artifacts page lists the CLI, the desktop app and Remote Control sessions, not cloud sessions: check a cloud session's list) uses the **Fallback** of "Live status board" below.
  - **`claude-artifacts` tools** (Claude Code's artifacts MCP server; the desktop app's local sessions since 2026-12-08): find the board with `list_artifacts` (`query`: the board title) and use its slug, never written into a repository. `get` → `db_get` (`path: "data/flaky/fixes/fix-NN"`); `query` → `db_query` (`where` as a list of `{field, op, value}`, `orderBy`); `list` → `db_list`; `update` / `set` / `batch` → `db_write` with one or several `ops` (`ifVersion` = the version read; several ops commit all or none); `str_replace` → `db_str_replace`; an artifact's sharing → `get_artifact` (`read`); a page → `publish_version` / `publish_files`. No `out_dir`: `as_file: true` saves the documents to a file instead; `limit` defaults to 100 a page, the rest follows with `nextCursor` as `cursor`.
  - **`Artifact` / `ArtifactData`** (built-in tools; the desktop app's local sessions until 2026-12-07): find the board with `Artifact` `action: "list"` and use its URL; `ArtifactData` takes the same actions with `url`, `collection`, `doc_id`, `if_version` and an `out_dir` for long results; `Artifact` reads an artifact's sharing and publishes a page.
- **Fallback:** a session with no board tools puts what it would write in its reply to the user, and stops.
- **Read first:** your record in `data/flaky/fixes`, its `next` above all. `data/flaky/sessions/current`, the list of live sessions, is retired (user decision, 2026-12-25): never read nor written.
- **Write:** your own fix record only, `data/flaky/fixes/<id>`, with `update`: `stage`, `summary` and `note` together, `updated_at`, `updated_by`, and what changed. Its fields, the stages, a new record: `board/README.md` section 4.
  - **Times:** every time a session writes to the board, in any collection, is the output of `date -u +%Y-%m-%dT%H:%M:%SZ` run just before the write, never an estimate. A field that records another moment says so where it is defined.
  - **Version check:** `get` the record first and pass its `version` with the write (`ifVersion`, or `if_version`). On a version conflict, re-read and redo the write.
  - **`next`, in place of a handover** (user decision, 2026-12-25): a fixer that stops before the end writes on its record what is left to do, in the imperative, with the branch and the open question if any. Whoever takes over starts from it (`/flaky-next <id>`) and deletes it (`{"__delete__": true}`) once done. No handover document is written any more; the old ones stay readable on the board.
- **Never** write session ids, scheduled-task ids or the board URL in a repository (files or commit messages). Refer to sessions by role (`fix-03 fixer`).
- **Status vs. knowledge:** status lives on the board only (the public site shows a coarse snapshot of it, `flaky-scan/fix-states.json`, `board/README.md` section 3). `KNOWLEDGE.md` keeps durable knowledge, and its fix log (key **Fix log**) is updated only when a fix reaches a final state (merged, closed without a merge, rejected, dropped or already-fixed; an open PR is not final), by Fixer protocol step 8 (`FIXER.md`).
- **Refreshing PR stages: `/flaky-kb-board-refresh`** (user rule, 2026-11-29; every morning since 2026-12-25): on demand, or by a scheduled task with `--morning`, always in a fresh session, never into an existing one. It alone polls pull requests, closes merged fixes and cleans up after them.
- **Candidates site** (the backlog of all stacks, grouped by next action): public, rebuilt from the committed scans by each push to `main`; no session publishes rows. What it shows and how it deploys, and how to write the board's page: `board/README.md`.
- **One board, one owner per field (user rule, 2026-12-04).** The board is the only status artifact: fix records (`data/flaky/fixes`) and repositories (`data/flaky/repos`, fields in `discovery/README.md` section 2). The page computes each repository's fix count; no prompt is stored in a repo document. Who writes which of its fields: that section.

### The repositories
- When you push the analysis repository's `main` and the push is rejected, run `git pull --no-rebase origin main` and push again. The pull makes a merge commit, so set the commit identity first (`KNOWLEDGE.md` "This analysis", key **Commit identity**; `LOCAL.md` section 2, or the cloud environment's variables). Never rebase an analysis's `main`: a rebase drops the merge commits that took the method, and replaying the method's first commit would delete the analysis (`METHOD-PATHS` header). Force-push rules of the analysis repository and its forks: `KNOWLEDGE.md` "This analysis", key **Force-push**.
- **One stack per target repository** (user decision, 2026-11-28): its fork, checklist, record-id prefix and state directories are in `KNOWLEDGE.md` "This analysis", **Stacks**. Unless key **Fork account and defaults** says otherwise, it works from a fork named `<repo>-fork` (the suffix avoids the same-name checkout clash with the upstream) and follows its PR checklist, every rule with a source, written and verified by the first fixer of the stack. New stacks: `discovery/README.md`.
- **On hold:** the user may set a whole repository aside, with a button of the board: no scan, no refresh, nothing shown, unless a command names it. `flaky-scan/README.md`, "Repositories on hold".
- **Scan data:** one state directory per scanned source, `flaky-scan/<dir>/`; what it holds and what is committed: `flaky-scan/README.md`, "Files".
- **Shared facts go through `main`**, never through messages between sessions: a lesson that matters to every stack goes in `KNOWLEDGE.md` (key **Lessons**), one that holds for any target in `PATTERNS.md`, a method change where the `METHOD-PATHS` header says.
- **A root cause stays "likely"** in every text while only an injected repro shows it (user decision; the cases: `KNOWLEDGE.md` "This analysis", "Examples of PROTOCOL.md rules").
- **Log retention: a rolling 90-day window is fine (user decision 2026-12-04).** GitHub job logs expire after about 90 days (`410 Gone` on older runs; the analysis's `SCAN-*.md` notes record where it hit, `KNOWLEDGE.md` "This analysis"). Nothing critical is lost: flakiness costs frustration and time, not data, and each stack's KB starts from the point where we can. So don't raise expiry as a concern, don't hurry a scan to beat it, and don't try to recover expired logs. Scan what is still there, write the real window in the `SCAN-*.md` (e.g. "older logs expired"), and move on.

### Starting sessions
- **One side per process (user rule, 2026-12-19):** a process (first check, stack setup, scan, fix) ends on the side where it started, local or cloud, and so does every session it starts. GitHub's own CI (the upstream's runs, a repro workflow on a fork, the nightly scan) belongs to neither side.
- **Session titles (user rule, 2026-12-16):** the sessions of a fix start with its board id, so the session list shows which fix each one works on:
  - fixer: `<board id> worker - <short description>`, e.g. `fix-48 worker - RouterTest temp file held on Windows`;
  - reviewer session: `<board id> review  - <short description>` (two spaces before the dash, to line up with `worker`), e.g. `fix-48 review  - RouterTest temp dir`; a later review of the same record: `<board id> review 2 - …`.

  The fixer renames **itself** as soon as its claim is written on the board, by itself or by `/flaky-next` (`FIXER.md` step 1), not before: until then the number can go to another session. If its record id changes later, it renames itself again. Tool: `set_session_title`, with `session_id: "self"` in the desktop app; in a cloud session, with the id `get_session` returns when called without one. The fixer gives the reviewer session its title when it starts it. Under 60 characters in all; the description names the test or component and the symptom, and a reviewer's never the cause or the fix (it must not carry the fixer's reasoning).

### Messages and replies (user rules, 2026-11-22 and 2026-11-23)
A message to a session wakes it for a full turn, which reads its whole context again: an extra wake costs a lot, a repeated sentence almost nothing.
1. The board is the only status channel. Message a session only when it must act or decide; no acknowledgement, no FYI, never to ask for its status.
2. Replies to the user: results only, at most 5 lines, own scope only: verdict, branch, board stage, blocker. No recap, no narration, no list of what others own; each record's `summary` says who acts next.

### Token cost (user rule, 2026-11-29)
Prices: claude-api skill, `shared/prompt-caching.md` (cached 2026-11-03; check the live pricing page before relying on the numbers).
- **What costs:** every turn re-reads the whole context. A cached read costs 0.05× the input price on Opus 5.5 and 5.6 (same prices). The cache lasts 1 h (5 min when the account is in usage overage); after that, the next turn writes the whole context again at 2×, so a wake after > 1 h idle costs ~40× a cached wake (300k context: ~$2.40 instead of ~$0.06 per model call). A turn makes several model calls, so a cached turn at 215-420k measured $0.3-0.4.
- **Measured baseline (2026-11-21..29, private artifact "Flaky cost baseline"):** 91 sessions, $660 (list price): cache writes 56%, cache reads 34%, output 10%. Wakes after more than 1 h idle made ~60% of the cost of the 8 most expensive sessions; two scheduled tasks that fired into a session cost $135. Sessions of 300k or more: 15% of sessions, 45% of cost. Two scans that read raw CI logs grew to 0.7-0.8M.
- **Rules:**
  1. No message to, and no scheduled task into, a session idle for more than 55 min unless it must act now. Scheduled work starts a fresh session each time.
  2. A session that starts others and does not need their result detaches them: their end would wake it.
  3. **Keep tool output out of the context:** send phpunit, composer, Docker and CI log output to a file, then `tail`/`grep` it. Never read a whole `out/BACKLOG.md` or `failures.jsonl`: `flaky_scan.py --dir <dir> seen --key/--run/--job [--occurrences N]` answers from them.
  4. **Model and effort** (the latest model of each tier): fixer and reviewer: Opus, high (user decision, 2026-11-29: code quality is worth the extra cost). `/flaky-next` too, since a session starts others at its own model and effort or below. Scans, triage, the board refresh: Sonnet, medium (half Opus's rates; fixer and reviewer check its verdicts again). Read-only helpers: Haiku, low; a prompt above 100k costs 5× more on Haiku 5.5.
  5. **Continue or replace a session:** last turn less than 55 min ago: go on in it. Idle for longer: go on under 100k of context (a rewrite costs $0.80 at most), start a new one from the record's `next` above. At 300k: write `next` and stop, every later turn is expensive. Never keep a session warm for nothing; a wait under ~3 h that is certain to end in work (CI due) may use one `send_later` under 55 min.
  6. **Impact check after a vocabulary change (user rule, 2026-12-08).** After changing a shared term or rule (a board stage, an annotate status, a field or file name, a protocol step, an owner), `git grep` the old and new term and add one line to the reply: "N other places use `<term>`: …". Then ask before the full pass (read board records or `manual.json` entries, challenge each place, migrate). Not after record updates, fix-log rows or board refreshes. Why: the grep is cheap; reading records is what costs.

## Where things went
Older notes, records and commit messages cite this file as it was before 2026-12-25:
| old | now |
|---|---|
| section 0, Live status board: fields, new fix, PR links, PR stages | `board/README.md` section 4 |
| section 0, One stack per repository; Ownership; coordinators | "Who does what" and section 0 above |
| section 0, Handover naming; Session lifecycle; New-session brief | gone: `next` (**Write**), Token cost rule 5, `/flaky-next <id>` |
| section 0, Communication budget | "Messages and replies" |
| section 0, retarget scheduled tasks; anything cloud only | `CLOUD.md` |
| section 1, Workflow and Fixer protocol, same step numbers | `FIXER.md` |
| section 1, "Someone else's pull request", "Windows-load fallback" | `FIXER-CASES.md` |
| section 1, Reviewer brief | `.claude/agents/flaky-reviewer.md`; the cloud subagent's: `CLOUD.md` section 7 |
