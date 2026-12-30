# Next steps after the scanner retrofit (plan, 2026-12-30)

**State:** a plan, reviewed by an independent agent, which tried step 4 on 14 repositories. Done of it: 2.1, 2.2, 3 and 6b. What came before: `flaky-scan/symfony/HANDOFF-2026-12-29.md`, "Progress". Whoever takes a step updates its line.

| # | step | needs from the user | state |
|---|---|---|---|
| 1 | Check the first nightly scan with the new code | nothing | to do, after about 10:00 UTC |
| 2 | Mend `upstream-changes` (done); test `scan-all` | nothing | 2.3 and 2.4 to do |
| 3 | Symfony: alerts, regressions, a cause fixed upstream | nothing (five CI verdicts given on 2026-12-30) | done on 2026-12-30: `flaky-scan/symfony/ANALYSIS-2026-12-30.md` |
| 4 | The other repositories: a full retrofit of five, the three checks on the 14 others | the list of hits before any status changes | done, the user's decisions wait: `RETROFIT-SUMMARY-2026-12-30.md` |
| 5 | Infection: too many logs | a choice, asked since 12-27 | waits for the user |
| 6 | Later: blind rulings, cards re-measured, porting | yes to each | late January, but for 6b |

**Order:** no step waits for another.

**Before pushing scan files** (`runs.jsonl`, `failures.jsonl`, `scan.json`…, all but `manual.json`): `gh run list --workflow scan.yml` shows none `queued` or `in_progress`, then pull. A push between the night's checkout and its own push makes it push nothing.

## 1. The first nightly scan with the new code
**Done (2026-12-30):** run 52719564186, `success`, on `e5a15f7c`, 147 new failure records; `onto` is on 51 of the 52 new or changed pull-request rows, in cakephp, maker-bundle, mongodb-odm and `pr`.

The schedule says 02:17 UTC, but GitHub started the last four between 08:37 and 09:45; they took 8 to 23 minutes.
- **The right run:** `gh run list --workflow scan.yml --event schedule --limit 1 --json createdAt,headSha,conclusion`, created on 12-30, on a commit that holds `299351ed`. Before it starts, the list shows yesterday's.
- **Check:** `success`; `onto` is on new pull-request rows of another repository than Symfony; the classes moved by the new failures only.
- **If it is red,** read the end of its log. Exit code 1: only the directories it names went back to their files, the others are pushed; start those again (`dirs` input of the workflow). Exit code 2: nothing was pushed.

**Done when** the checks hold on one scheduled run.

## 2. Mend and test
1. **Done (2026-12-30): `upstream-changes` could answer "none" when git had failed.** It now stops with git's message; "none" means that everything was read. Six clones lack file contents (`blob:none`: cakephp, doctrine-extensions, google-cloud-php, mongodb-odm, phpmyadmin, sentry-php): with no network the command stops there, with it git fetches them as it goes.
2. **Dropped (user, 2026-12-30): tests on Python 3.9 and 3.11.** The tool runs here and on the workflows' `ubuntu-24.04`, both on 3.12: the documentation now says 3.12 or later. To look at again if others are to use the method.
3. **`scan-all`:** `--dirs composer`, in a worktree, outside the night's run. Done when the report has no `DISAGREE` and the clone has a commit graph. The scan files it leaves are committed as any scan, or discarded.
4. **`--unshallow`:** no clone is shallow, so 3 does not test it. A selftest of `scan-all` with a shallow clone.

## 3. Symfony
As `/flaky-scan symfony/symfony` says (triage, then analysis), in a worktree.

**Logs:** the local cache holds few recent ones (since 12-24: 2 of 30 jobs in `symfony/`, 4 of 11 in `pr/`). The others are in the `scan-logs` artifact of each night (`gh run download <id> -n scan-logs`). To try a `parser.infra` rule: hard-link the main checkout's `cache/` into the worktree (`cp -al`), add the downloaded `logs/`, `jobs/` and `runs/` with `cp -rn` (a plain `cp` over a hard-linked file writes into the main checkout's cache), then `parse` there.

1. **13 alerts of `wontfix`** (9 in `symfony/`, 4 in `pr/`): group the failures since each ruling by last lines. A message several share gets a rule. Rule the rest again, with a note.
2. **The raw.githubusercontent.com entry:** one cause for both directories, then the user's `actionable` verdict. To tell them: symfony/symfony#70250 made one `curl` try again, but `composer update` still fails when the recipes index answers 503; no upstream issue was found.
3. **`httpclient-pause-max-duration-margin`:** record symfony/symfony#68245 (6.4, 12814e74077). Its diff widens the margin the cause describes; compare with the one failure first.
4. **The other commits `upstream-changes` lists:** judge each; `read <sha>: …` in the notes for those that are no fix.
5. **Four `regressed` tests**, all in `pr/`. Each gets a new cause that says why the fix did not hold, or a note that keeps it as a watch:

| test | fix that did not hold | failures since |
|---|---|---|
| `AsyncDecoratorTraitTest::testPauseBeforeTheRequestIsSent` | fix-20 | 4. First check whether the product still waits (handoff, item 2) |
| `JsonLinksetParserTest::testParseTimeGrowsLinearly` | fix-46-82 | 1 |
| `AmpHttpClientTest::testBackpressureLimitsUnreadChunkedResponseData` | symfony/symfony#67637 (record fix-39) | 1 |
| `AmpSqlTransportTest::testSetupIsIdempotent` | fix-02 | 1, on file before the retrofit. Its notes name amphp/sql-common 2.0.6 as the root fix: did that job have it? |

6. **10 `fixed` entries with neither pull request nor commit** (7 in `symfony/`, 3 in `pr/`): find the fix, or say in the notes that there is none.
7. **6b below**, at the same time.

**Done when** `alerts` and `to_classify` are 0 for symfony/symfony, or the reply says why not. Fixes: `/flaky-next`, on the user's choice.

## 4. The three checks on the other repositories
**Changed by the user (2026-12-30):** a full study of phpmyadmin, cakephp, codeigniter4, composer and debugbar, the three checks on the others, nothing on the repositories on hold: `RETROFIT-PLAN-2026-12-30.md`. This section stays the reference for how the checks are run; its list of repositories no longer holds.

**Before that, not the full study:** at most 5 fixes merged since 12-10 in any of them, against 27 in Symfony, and their cards are as old as those already studied.

**Which:** cakephp, codeigniter4, composer, debugbar, doctrine-extensions, google-cloud-php, guzzle, infection (last: 810 MB of cache), maker-bundle, mongodb-odm, paratest, phpmyadmin, phpspreadsheet, predis, sentry-php, ux.
- **On hold, left out (user, 2026-12-30):** livewire and laravel.
- **Left out, no clone here:** ai, aws-sdk-php, phpstan-src. One open cause between them.

**How.** `classify --repo` writes `regressed` into `manual.json` by itself, so first on a copy, one repository at a time:
1. `git fetch upstream` in the clone.
2. Copy the state directory: `scan.json`, `*.jsonl`, `manual.json` and `causes.json` with `cp`, **never a hard link** (they are rewritten in place); `cache/` with `cp -al` inside `/home/clem/DEV`, with `cp -a` in `/tmp`, which is another disk and refuses hard links.
3. `parse`, then `grep -c '"onto"' runs.jsonl`: 0 in a repository with pull-request runs means that the cache was not read.
4. `backfill --repo <clone> --remote upstream`: ux (4 fixes) and guzzle (1, needs `--branches 8.3`). Read each "no commit" line.
5. `classify --repo <clone>`, then `upstream-changes --repo <clone>`.
6. Read each hit. For a regression, the failing job's log against one of before the fix: in Symfony two hits were false alarms, and one that had been dismissed was real.

**What the review's trial gives** (14 repositories, clones not fetched, logs and diffs not read):

| | hits |
|---|---|
| regressions | 1: ux, `Turbo Broadcast — entity stored as a proxy…`, run 45856407749. Its notes suggest a false alarm |
| commits to read | about 14: codeigniter4 10 (one cause, mostly merges), ux 2, guzzle 1 (#4112), sentry-php 1 |
| not known yet | google-cloud-php (below), cakephp (stopped), infection and doctrine-extensions (not tried) |

**google-cloud-php:** its branch tip lacks 46,929 file contents, which git fetches during the command; how long that takes is not measured. Fetch them first, in the background, or leave `upstream-changes` out for it and write that in its line of the table.

So it is small. If a repository still gives more than 10 regressions: group them by fix and message, read one log a group, and report before going on.

**Out:** one table for the user, a line per repository even with no hit: what was found, by the merge line or by the branch tip, what the log says, the proposed status, how many failures could not be placed (ux 66, guzzle 21), how many pull-request runs had a log (ux 121 of 477, guzzle 23 of 52).

**On the user's yes,** in a worktree, one `[A]` commit per repository: the statuses; `annotate --cleared <branch>=<day> --why …` for each false alarm, or it comes back at every scan with a clone; `read <sha>: …` for each commit that is no fix.

**Done when** a second `classify --repo` and `upstream-changes` list nothing unread. After that, `/flaky-scan` does it, but only for a repository where something waits: repeat this step about once a month.

## 5. Infection
`flaky-scan/infection/HANDOFF-2026-12-27.md` (not committed) has the figures and three options: 10 broken runs make 98 % of its records. It leans to option 1, keeping a few jobs of a run broken as a whole. The user chooses; then a session of its own.

## 6. Later
- **6a. The six checks before a mechanism is written** (handoff, "What needs something else"): not before 6c says that the skill of 12-25 and M3 are not enough.
- **6b. Rulings that still hide failures (done with step 3):** about 10 `UNATTRIBUTED` entries of symfony/symfony are `not-flaky` or bare `triaged`, up to 45 runs since. Ruled again as `wontfix`, they get a date and an alert. No code. With step 3.
- **6c. The cards re-measured:** late January, those written since 12-25 whose fix has merged, all repositories together, by the method of the handoff ("Next", step 3). Worth it from about 15 such fixes.
- **6d. Push and pull-request failures judged together:** a trial that changes many entries. After 6c.
- **6e. Porting** `held`, `silent`, `onfile`, `upstream`, `bound` and `python` to the method: the conditions in `KNOWLEDGE.md`, key **Trials**, wait for the user's confirmation. Until then the Drupal analysis does not have them. The mending in 2.1 restarts the count of `upstream`.

## What the user decides
1. Step 4: decided on 2026-12-30, Laravel and Livewire are left out.
2. Step 5: which option for Infection? Suggested: option 1.
3. Step 6e: the porting conditions, as written or others?
