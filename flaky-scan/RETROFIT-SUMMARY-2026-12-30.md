# Retrofit of 19 repositories: summary and decisions, 2026-12-30

Plan: `RETROFIT-PLAN-2026-12-30.md`. Each report was reviewed by an independent agent, GREEN; this summary was not. **Decided by the user on 2026-12-30:** decisions 1 and 3, and scanner changes 1 to 4, are applied ("What the user decides"); changes 5 to 9 and decision 4 wait.

## Result
| repository | flaky fixes that failed in our data | cards written before the fix | blind cards of today | report |
|---|---|---|---|---|
| debugbar | 1 | 1: right, one piece of evidence wrong (a fixer's note) | 1 right | `debugbar/` |
| phpmyadmin | 8 | 6: 3 right, 3 partly right | 2 right | `phpmyadmin/` |
| cakephp | 10 | 1 right; 2 fixes missed | 5 right, 1 wrong | `cakephp/` |
| codeigniter4 | 12 | 1 right; 2 fixes missed | 7 right, 1 partly right | `codeigniter4/` |
| composer | 2 | none possible | 2 right | `composer/` |
| **total** | **33** | **8 cards: 5 right, 3 partly right; 4 fixes missed** (debugbar's note, by a fixer, not counted) | **19: 17 right, 1 partly, 1 wrong** | `<dir>/RETROFIT-2026-12-30.md` |

The three checks on the 14 others (`RETROFIT-LIGHT-2026-12-30.md`): no fix has failed again (3 false alarms), 1 cause fixed upstream (guzzle), 7 missing commits found.

- **The diagnosis is sound when the logs and the code are read.** Symfony's cards of early December did worse (8 right of 25 judged), but the two do not compare directly: the blind agents ran on a larger model than the scan's, with every log.
- **What went wrong is before the diagnosis:** a flake called `real`, which nobody opens; a fix that upstream had already made; one entry that mixes two causes.
- **cakephp/cakephp#20095 does not hold:** merged on 12-29, failed the same way nine hours later (job 162605379019). `sqlserver-localdb-start` stays open.

## Scanner changes, by importance
Each is a trial commit `[T]`, on the user's yes. "Tried": in a copy, on the other directories too.

| # | change | why | tried |
|---|---|---|---|
| 1 | List the runs without `status=`, filter afterwards; then collect the hidden runs once for every repository | GitHub leaves some completed runs out of the filtered list: 11 of 941 in composer, 7 of 490 in one week of cakephp, 4 of these 18 being failures | the lists compared; no code yet |
| 2 | Read the message only, not the test's name, for the rule "deprecation" | 47 of 256 such entries are `real` for their name alone, in 13 directories | counted |
| 3 | Two failed jobs of one run with the same name no longer cut a series | a bug; 1 entry moves | yes, selftest passes |
| 4 | `classify --repo` names the commits git does not know | a wrong commit on file (codeigniter4#10855) turned its check off | no |
| 5 | Read PHPUnit's testdox output (option) | 156 Selenium failures of phpmyadmin get a name; 3 of 5 fixes become `flaky` by rule | yes, `phpmyadmin/testdox-parser.patch` |
| 6 | A triage list: `real`, but the failed jobs change from run to run | it finds the two flakes missed in cakephp, but its 5 hits in codeigniter4 are false: count successful jobs only first | `cakephp/mixed-matrix-trial.py` |
| 7 | A GitHub branch `2.x` is no longer the newest | ux: 4 fixes and 18 failures that nothing shows | no |
| 8 | `upstream-changes` fetches the missing files together | minutes become seconds on `blob:none` clones | by hand |
| 9 | "Cannot place" leaves out failures older than the merge | 142 would become 6 | counted |

## Instructions of the triage and the analysis
The most useful, each seen in at least two repositories:
1. **Quote the failing line of the test and explain it,** and compare the duration with the timeout, before a mechanism is written.
2. **Look for the fix upstream before a card, a "watch" or a "wontfix":** by the test's name in pull request descriptions, in the workflow's history, in closed pull requests that were merged by hand.
3. **Count the failures by job and by installed versions** before a `real` becomes `flaky`: a cell that always fails is another cause. Compare the runner image and the PHP version too.
4. **"Order-dependent" needs a random order in the log.**

## What the user decides
1. **Applied 2026-12-30.** **The proposed record changes,** as commands in the six reports: about 166 entries to `fixed`, 153 of them in codeigniter4 (one cause); the rest is notes, evidence, commits, false alarms and CI names. Suggested: yes to all. They touch `scan.json`, so not while a nightly scan runs.
2. **1 to 4 applied 2026-12-30** (`[T]` commits `hidden`, `named`, `twins`, `unknown`), and the hidden runs collected: 323 runs in 16 of 21 directories, 40 of them with failed jobs (some green after a re-run). **The scanner changes.** Suggested: 1 to 4 first (missing data, or wrong answers given silently), then 5, 7, 8 and 9; 6 once corrected.
3. **Applied 2026-12-30.** **The four instructions** in the skill. Suggested: yes.
4. **Waits, the card exists** (`mssql-apt-key-download`)**:** the Microsoft signing key that fails to download in codeigniter4 (6 jobs, still open): worth a fix or not?

## Limits
- Most fixes of debugbar and phpmyadmin are ours: "right" there means "agrees with our fixer".
- "Blind" is by instruction, each agent's commands checked afterwards. One cause of codeigniter4 was left out (the limit of 8).
- `upstream-changes` reads PHP tests only: 1 of ux's 12 open causes, none of infection's 6.
- The counts of the reports lack the hidden runs of change 1, collected afterwards.
