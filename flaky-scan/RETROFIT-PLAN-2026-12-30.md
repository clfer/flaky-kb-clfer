# Retrofit of the other repositories (plan, 2026-12-30)

**Asked by the user:** a full retrofit on phpmyadmin, cakephp, codeigniter4, composer and debugbar; a light one on the others; none on the repositories on hold (laravel, livewire).

**State:** a plan, reviewed by an independent agent, which tried the copy, the checks and the replay; carried out in the night of 12-30 ("Progress"). It replaces the scope of step 4 of `NEXT-STEPS-2026-12-30.md`. The model is the Symfony study: `symfony/HANDOFF-2026-12-29.md`.

**Limits of the whole work:** nothing is posted upstream, no fix is started, and no status changes before the user's yes.

## Progress
**Finished on 2026-12-30.** Results, scanner changes and decisions: `RETROFIT-SUMMARY-2026-12-30.md`.

**Asked by the user (2026-12-30):** all of it autonomously, overnight, one repository and one subagent at a time; a blocker is logged and the next repository taken. Status changes still wait for the user's yes: they are listed in the reports.

| # | directory | state | blockers |
|---|---|---|---|
| 1 | debugbar | done: `debugbar/RETROFIT-2026-12-30.md`, reviewed GREEN (round 2); 4 proposed changes | none |
| 2 | phpmyadmin | done: `phpmyadmin/RETROFIT-2026-12-30.md`, reviewed GREEN (round 3); 4 proposed changes; a parser trial kept as a patch | none |
| 3 | the 14 light ones | done: `RETROFIT-LIGHT-2026-12-30.md`, reviewed GREEN (round 2); 1 status to change, notes and commits for 7 directories | none |
| 4 | cakephp | done: `cakephp/RETROFIT-2026-12-30.md`, reviewed GREEN (round 2); #20095 does not hold; 8 groups of proposed changes; a triage trial kept as a script | none |
| 5 | codeigniter4 | done: `codeigniter4/RETROFIT-2026-12-30.md`, reviewed GREEN (round 2); 7 groups of proposed changes, 153 entries to `fixed`; one new CI card to rule | none |
| 6 | composer | done: `composer/RETROFIT-2026-12-30.md`, reviewed GREEN (round 2); 7 groups of proposed changes | none |

## What limits the full study
The five were first checked on 12-19 (phpmyadmin, codeigniter4, composer; recorded on 12-22) or 12-24. Most of their flaky fixes were merged before that, so few have a card written before the fix.

| directory | fixes already linked to failures in our data | with an earlier card | failed jobs with a cached log | look at first |
|---|---|---|---|---|
| `debugbar` | 1: 2109 | 0 | 774 of 783 | today's rules call it `real` (two entries, 60 and 10 failures): a rule miss |
| `phpmyadmin` | 6: 20532, 20727, 20731, 20732, 20734, 20741; to rule in or out: 679a39777d (`HttpRequestTest`, a product bug), which is #20618, merged by hand | 5, all but 20532 | 1471 of 1471 | the parser reads no test name in the Selenium logs (testdox, `✘ …`), so five fixes sit in `UNATTRIBUTED` entries: a scanner candidate |
| `cakephp` | 5: 19658, 19838, 19891, 19949, 19959; and 20095, not linked yet; to rule in or out: 20002 (a first LocalDB retry, which did not hold) and 2e55342 (the phive token) | 1: 20095 | 1404 of 1535 | 20095 (12-29) does what the card of `sqlserver-localdb-start` proposed; that cause is still open here |
| `codeigniter4` | 9: 10647, 10777, 10798, 10854, 10855, 10857, 10923, 10937, 10977; 10965 is a version bump of setup-php, to rule in or out | 1: 10977 | 385 of 411 | one cause holds 163 entries |
| `composer` | 1: 13343 | 0 | 127 of 129 | small |

Step 1 may add to these lists.

## Full retrofit, one repository at a time
**Order:** debugbar, phpmyadmin, then the light checks, then cakephp, codeigniter4, composer. The first two try every step: debugbar the blind diagnosis, phpmyadmin the earlier cards. The method is adjusted after them.

1. **List the fixes.** `git fetch upstream` in the clone first: several were last fetched before the latest merges. Then:
   - the distinct `fixed_by` of `manual.json`, pull requests and bare commits;
   - merged pull requests since the window's start (`since` in `scan.json`), by title, then by diff;
   - `git log` on the tests and the workflows, for fixes pushed without a pull request.

   Keep those of a flaky test or CI job, and split them: **failed in our data** (studied) and **never failed in our data** (one count, no study).
2. **Refresh a copy** of the state directory: `NEXT-STEPS-2026-12-30.md`, step 4, "How", 1 to 3. None of the five has `onto` in `runs.jsonl` yet. Then the three checks, 4 to 6 there. No log is downloaded: a job without one is counted as "could not be checked".
3. **Replay the rules** on the failures of before each merge. `classify` has no option for it; in a scratch directory per fix:
   1. The merge time: `fixed_by.merged_at`, or `gh`. Keep the runs whose `created_at` in `allruns.jsonl` is earlier (`runs.jsonl` has the day only).
   2. Cut `runs.jsonl`, `allruns.jsonl` and `failures.jsonl` to them; in the last, both the `jobs` lists and the `job_id` lines: a job with no run stops the scanner. A failure line left with no job can stay or go.
   3. `manual.json` becomes `{}`, and `known_breakages` leaves `scan.json`: both are rulings. `parser.infra` stays, since the failures were already read with it: mark an entry it named as "named by a rule of ours".
   4. `classify` **without** `--repo`, then look the entries up in `out/backlog.json`: flaky, real, infra, unknown or absent, and the number of failures.

   It says what **today's** parser and rules make of the old failures, not what the scan said then; and a run made green after the merge still counts as green. An `UNATTRIBUTED` entry mixes causes: there the replay says nothing about the rules.
4. **Judge the diagnosis** against the merged diff. Two measures, two columns, never added up:
   - **The card of the time:** its first text in git before the merge. Say when a fixer wrote it, or when it cites another fix.
   - **A blind card of today,** where there was none: a subagent writes it. One per distinct cause that failed before its merge, about 15 for the five repositories. "Blind diagnosis" below.
5. **Report:** `flaky-scan/<dir>/RETROFIT-<date>.md`, one line per fix with its evidence:
   - right, partly right, wrong;
   - missed: failed in our data, no diagnosis;
   - dismissed: a ruling closed it;
   - not judged, and why: first failure on the day of the fix, no usable log or code, first text later than the fix.

   For each that is not right, whether the remedy is the scanner, the instructions or the data. The hits of the three checks. The limits: the phpmyadmin fixes 20727, 20731, 20732, 20734 and 20741, 10977, 13343 and 2109 are ours, so "right" means there "agrees with our fixer".
6. **Independent review** of the report by a subagent, then its commit, then the next repository.

**Scanner changes** wait for the five reports, so that the quirk of one repository does not become a general rule. Then a list for the user, trial commits `[T]` on their yes.

### Blind diagnosis
Blind by instruction, checked afterwards: nothing on this machine prevents an agent from reading elsewhere. It may also get this repository's `CLAUDE.md` and the memory index without opening a file: they describe the work but name no cause.
- **One directory** per cause, outside `/home/clem/DEV/clfer`, with a neutral name (no slug, no fix number). The agent is told that it is the only place it may read, with no network and no `git`, and is not told that a fix exists.
- **In it:** the logs of the chosen failing jobs, run before the merge, never on the fix's own branch; and the code.
- **The code:** `git archive` of a failing commit, a push or schedule run if there is one. The head commits of most pull-request runs are not in the clones: then the base commit (`onto`), and the card's line says so. In phpmyadmin and cakephp (`blob:none`) git fetches the contents into the clone.
- **The instructions:** the "Analysis" steps of the skill, copied into the prompt, without what they normally have and is withheld here: causes on file, `PATTERNS.md`, `FIXES.md`, `repro/`, upstream's history. So it measures the reasoning part of today's instructions, not the whole.
- **Afterwards,** the main session reads the commands the agent ran (its transcript, `subagents/agent-<id>.jsonl` in the session's directory). One access outside the directory: the card is not judged.

## Light retrofit: the three checks
| group | directories |
|---|---|
| clone here (10) | google-cloud-php, guzzle, infection (last: 810 MB of cache), maker-bundle, mongodb-odm, paratest, phpspreadsheet, predis, sentry-php, ux |
| clone to make (2) | aws-sdk-php (1 fix, 1 open cause; about 760 MB on GitHub), phpstan-src (28 fixes, no cause, so regressions only; about 105 MB; not in the nightly scan, data until 12-27) |
| nothing to check (2) | ai (no cause; 1 fix with no commit on file: symfony/ai#2943, merged 2026-11-14 as 9b41fdcbe6f, to record on the user's yes), doctrine-extensions (no fix, no cause): one line each in the table |
| left out | laravel, livewire: on hold. symfony, pr: done |

- **The checks** and how to run them on a copy: `NEXT-STEPS-2026-12-30.md`, step 4, "How", and the trial's results. `backfill` takes the remote `origin` by default: `--remote upstream`.
- **The two clones,** local, no fork: `git clone --filter=blob:none --no-checkout -o upstream <url>`. Never `--depth`: a shallow clone turns the checks off.
- **Out:** one table for the user, one line per directory even with no hit.
- **On the user's yes:** as that step says, in a worktree, one `[A]` commit per repository. The same for the hits of the five full studies, the closing of `sqlserver-localdb-start` included: proposed only after some days without a failure (20095 was merged on 12-29, our data ends on 12-28), with the branches that have the fix.

## Done when
The five reports are reviewed and on `main`, the table covers the 14, the user has ruled the proposed changes, and a second run of the checks lists nothing unread.
