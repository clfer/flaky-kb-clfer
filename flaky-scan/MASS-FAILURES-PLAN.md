# Mass failures: one row per message, and lose no flake

Plan of 2026-12-27, second version, after an independent review; built the same day, with the user's approval. **Where it stands: "Progress" at the end.** A **mass failure** is one problem that fails many tests of a job with the same message: an extension that did not install, a syntax error, a dead database.

## Goal
1. The Candidates site holds and counts one row per message, not one per test that failed with it.
2. No flaky test, cause or ruling is lost, and none is harder to find.
3. A mass failure that may itself be flaky is put before the triage. The limits of this are written in step 3.

## What was measured (2026-12-27, 23 directories, 16,174 backlog entries, after the Predis rule)
"Mass" = at least 20 distinct test methods (data sets folded) with the same signature in one job.

| Finding | Figure |
|---|---|
| Rows in "Real bug signature" on the live site | 12,103 |
| of which second copies of a test and signature that `symfony/` and `pr/` both hold | 682 |
| Message groups the page makes of them, all repositories together; per repository, added up | 1,300; 1,392 |
| `realsig.json`, before and with one row per repository and message | 8.7 MB; 6.5 MB (each test keeps the link to its latest job) |
| Squash in the backlog before the verdict, today's left-out runs still out: verdicts already given that change | 19 |
| Runs left out as broken (`broken_run_max_entries`), and those that passed on a re-run | 102; 3 |

- **"Mass" does not mean "not flaky".** `random-order-codeigniter-php-rewritten` (CodeIgniter) is flaky and fails up to 100 test methods of a job.
- **A flaky CI failure is filed as real today.** CodeIgniter, job `DatabaseLive (8.3, OCI8, 8.0)`, 3 runs: 49467860803 and 49467944478 (2026-12-15), 50380076942 (2026-12-18). Each log says `Could not install oci8 on PHP 8.3.x`, then every test fails. The first and the third passed on a re-run, but are left out as broken, so the 1,045 entries of the second read "real".

## Plan

### Step 1. One row per message, made when the site is published
`pages` groups the "Real bug signature" rows in Python: one row per repository and message (its numbers replaced, the key `byMessage` uses now), with its tests inside. The page shows these rows instead of grouping them itself.
- Copies of one test and signature in several directories of a repository become one.
- The headline of a repository is its number of rows. "All repositories" joins equal keys, and `pages` writes that count too, since the per-repository ones do not add up. The label is "messages", not "problems": `Failed asserting that two strings are identical.` is many problems.
- "Others" shows messages the same way, as the sum of its sections.
- Backlog, verdicts, briefs, `seen` and `annotate` are not touched.
- Done when: `out/backlog.json` is identical in the 23 directories; every repository + test + signature of the old file is in the new one; a selftest covers the grouping, the copies and the counts (the one that reads `realsig_by_dir` changes); and in a browser the headline equals the rows shown, for all repositories and for two of them.

### Step 2. An environment that failed gives one entry, of the right class
Three changes that go together:
1. A `known_breakages` rule may say `"kind": "infra"`: one `INFRA <label>` entry, class infra, on a CI card. Such a rule also takes the jobs that passed on a re-run. Without it, the rule works as for Predis (`breakage`, class real).
2. A run that passed on a re-run is never left out as broken: the same commit went green, so the branch did not break the suite. This changes 3 runs. Alone it would put 1,141 `oci8` entries before the triage, hence with 1 and 3.
3. The rule for `oci8`, and its CI card.
- Expected, from a simulation on a copy: codeigniter4 goes from 1,896 to 851 entries, `oci8` is one infra entry with 3 failures, and no run is left out there. 9 entries already ruled not flaky change their automatic class and keep their ruling. phpmyadmin: 200 entries already fixed change their automatic class only.
- Done when: the difference is exactly that, and the other 21 directories are identical.

### Step 3. Alerts for mass failures that may be flaky
`classify` writes `out/alerts.json`, over all records, left-out runs included. An alert is a question for the triage, never a verdict: a dependency released in between also turns a run green.

| Trigger | Today |
|---|---|
| A job of the mass failure is in a run that passed on a re-run | 5 signatures, `oci8` among them; 3 have rulings or a cause on entries |
| Every run with the signature is on a maintained branch, between two green runs of its workflow. On other branches (9 signatures) it was only a commit that the next one mended | 3 signatures, 2 of them with entries filed real and not ruled: mongodb-odm `213558d8` (580 entries, one run; two sibling entries are already ruled a lost server) and symfony `a58af640` |

- A third trigger, any left-out run that passed on a re-run, is not needed since step 2: such a run is no longer left out, and its entries go to the triage by themselves.
- **Closing an alert:** by signature, with a reason and a date, in a committed file of the directory. An alert stays open until it is closed there, or every entry of its signature has a cause or a class that comes and goes; a closed one opens again when it happens in another run.
- **A reader:** `pipe` counts the open alerts, and `/flaky-scan` no longer skips a repository that has some.
- **What it still misses:** a transient failure with no re-run on a branch that is not maintained, or with no later run yet (codeigniter4 `a6f3613c`, a lost SQL Server connection, 81 entries); fewer than 20 methods; a message that differs from test to test. On GitHub, a re-run counts only when the whole run went green.
- Done when: it lists the signatures above and no others, a closed alert stays closed after a new `classify`, and `out/backlog.json` is identical.

## Not proposed
- **Squash in the backlog.** It would change 19 verdicts, or, done after the verdict, add an entry type that `seen`, `annotate`, `inherit_decisions_from` and the site's merge must know. Step 1 gives the same relief without either.
- **Bring back the 99 other left-out runs.** They return 513 entries less those of step 2, most of them a branch's own breakage.

## Rollout
In this order, one `[T] mass: ...` commit per step here, ported later; the data of step 2 in an `[A]` commit. This file belongs to the analysis, not to the method. Every step passes the selftest and `rebuild-check` before its push.

## Progress
The three steps are built, on `main` and on the site. Nothing is unfinished, no branch or worktree holds anything.

What is left, none of it started:
- **Next scans:** the first `/flaky-scan` that meets an alert says whether the skill's step 4 is clear. Count the uses of the trial from then (`KNOWLEDGE.md` key **Trials**).
- **Possible, not planned:** an `infra` rule for the MongoDB Atlas Local outage would turn its 580 "real" entries into one, but two of them are ruled on a cause of flaky tests, which a CI entry cannot join.

| Step | State |
|---|---|
| 1. One row per message | done 2026-12-27. 12,103 rows became 1,392 (1,300 messages, 11,421 tests, the same failures); every other file of the site identical. In a browser, the 19 sections of Others listed what their headline says, for all repositories, symfony, predis and CodeIgniter |
| 2. Environment that failed | done 2026-12-27. codeigniter4 1,896 -> 852 entries: 1,045 real and unruled ones became `INFRA setup-php could not install oci8` (3 failures, cause `setup-php-oci8-install`, ruled fixed the same day: setup-php 2.41.0, already on `develop`). The rule is anchored so that a ruled entry whose message quotes the same text stays: hence 852, not 851. 9 ruled entries there and 200 fixed ones in phpmyadmin changed their automatic class only; the 21 other directories are identical |
| 3. Alerts | done 2026-12-27. 7 alerts: 4 already ruled, 3 closed the same day from what is on file (a dead MongoDB server, a cURL break mended upstream, a runner glitch). The 23 backlogs are identical. `alerts` command, `pipe`, both skills, README |
| Code review | done 2026-12-27, by an independent agent, fixed the same day. A ruling no longer closes an alert, only a cause or an override that says it comes and goes (one Symfony alert opened again and was closed with its reason). A job that passed on its own GitLab retry stays when its pipeline is left out. A run re-run green after it was read counts as such: 24 entries of `pr/` and `symfony/` changed their automatic class, one of them had no ruling and got one. A rule says which decisions it covers. The site's Scans table shows the alerts. 21 mutations of this code are all caught; no real GitLab scan has run it |
| Port to `clfer/flaky-kb` | not part of this work: on the user's yes, once the trial has run (`KNOWLEDGE.md` key **Trials**) |
