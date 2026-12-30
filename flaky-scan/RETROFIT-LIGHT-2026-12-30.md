# Light retrofit: the three checks on 14 repositories, 2026-12-30

Plan: `flaky-scan/RETROFIT-PLAN-2026-12-30.md`, "Light retrofit: the three checks". Procedure: step 4 of `NEXT-STEPS-2026-12-30.md`. No full study, no replay, no blind diagnosis. The checks ran on copies, with clones fetched on 12-30; nothing is changed but this file. Data until 2026-12-28 (phpstan-src: 12-27).

## Result
| | |
|---|---|
| fixes that did not hold | **none**: 3 alarms, in ux (1) and phpstan-src (2), all false |
| fixed upstream without our knowing | **1**: guzzle, `guzzle-interim-response-timeout-margin`, by #4112 |
| upstream commits read that are no fix | 6: sentry-php 1, ux 2, google-cloud-php 2, aws-sdk-php 1 |
| missing fix commits | 7 found: ux 5, guzzle 1 (`backfill`), ai 1 (by hand) |
| failures that the check could not place and that came after the fix | 6, placed through GitHub's compare API: none had the fix |

**One status would change** (guzzle, `triaged` to `fixed`). The rest is notes, commits and three false alarms to clear.

## The table
"Not placed": failed jobs that the clone cannot put before or after a fix. "After the merge": those of them that could be a regression. "Causes read": open causes that `upstream-changes` can read, those with a PHP test; it does not look at the others.

| directory | regressions | upstream commits to read | `backfill` | not placed (after the merge) | PR runs with a log | causes read | proposed |
|---|---|---|---|---|---|---|---|
| ai | not run: no clone | no cause | #2943 has no commit; found by hand | not run | 99 of 177 | no cause | record 9b41fdcbe6f |
| aws-sdk-php | 0 | 1: d068bcda3a9, no fix | complete | 0 | 26 of 28 | 1 of 1 | a note |
| doctrine-extensions | no fix on file | no cause | nothing to do | not run | 17 of 17 | no cause | nothing |
| google-cloud-php | 0 | 2: 2b7de0c8886, 6384e4450d9, no fix | complete | 2 (0) | 157 of 158 | 6 of 6 | a note |
| guzzle | 0 | 1: 74a0974f260 (#4112), **the fix** | 1 of 1 found | 21 (1) | 23 of 52 | 4 of 6 | `fixed`; 1 commit |
| infection | 0 | none | complete | 18 (0) | 410 of 431 | 0 of 6 | nothing |
| maker-bundle | 0 | none | complete | 6 (0) | 16 of 55 | 1 of 3 | nothing |
| mongodb-odm | no fix on file | none | nothing to do | 0 | 25 of 25 | 4 of 4 | nothing |
| paratest | 0 | none | complete | 6 (0) | 11 of 11 | 0 of 1 | nothing |
| phpspreadsheet | no fix on file | none | nothing to do | 0 | 58 of 92 | 3 of 3 | nothing |
| phpstan-src | 2, by the merge line: **false alarms** | no cause | complete | 0 | 1095 of 1095 | no cause | clear both |
| predis | 0 | none | complete | 18 (0) | 177 of 181 | 1 of 1 | nothing |
| sentry-php | 0 | 1: 250c78be406, no fix | complete | 5 (4) | 36 of 36 | 2 of 4 | a note |
| ux | 1, by the branch tip: **false alarm** | 2: 2a2702d503c, f866b267272, no fix | 5 of 5 found | 66 (1) | 121 of 477 | 1 of 12 | clear it; 5 commits; notes |

## The regressions, read
### phpstan-src: two tests of `BaselineNeonErrorFormatterIntegrationTest` (fix #6797)
- **Found by** the merge line: the base commit named in the logs holds the fix. Runs 51543520652 (12-24) and 51774106603 (12-25), Windows, one pull request.
- **The logs** (jobs 159297958629, 160058211473): 11 tests fail in each, among them `Undefined constant "SIGTERM"` in five. That constant does not exist on Windows. The two tests start `phpstan` in a process and hide its output, so they say only "Could not clear result cache" and "Syntax error".
- **Before the fix** (jobs 120846325647, 10-24, and 107279349345, 09-23): one of the two tests fails, alone in its job.
- **The next commit** of the pull request passed (run 51775888672, 12-25), 20 minutes before its merge.
- **So:** a break of the pull request itself, #7530, which adds a signal to stop a stuck worker. That these two tests died of the same constant is inferred: they hide the message. The race of #6797 is not back.

### ux: "Turbo Broadcast — entity stored as a proxy is broadcast on update" (fix #4249)
- **Found by** the branch tip: run 45856407749 (11-26) has no log in the cache. Two of its six logs were read from GitHub (jobs 140035911760, 140035911866).
- **The logs:** the three broadcast tests fail together, in both jobs, because no broadcast reaches the page at all. This one stops at its first submit, with an empty list. The code shown is the fixed one (`submitFrameForm`).
- **Before the fix** (job 125789556960, 11-03): the list holds two artists, #3 and #4: the second submit created one instead of updating the first. That is the race.
- **Around it:** all six jobs of the commit failed; the 11 browser runs of other branches in the same minute passed; the next commit of the same pull request (#4366) passed.
- **Why,** read in the diffs, not run: the failing commit made the backslashes of static attributes literal. The pages subscribe with `topics="App\\Entity\\Turbo\\Artist"`, so they listened to a topic with doubled backslashes. The next commit reads escape sequences again.
- **So:** a break of the pull request itself, with the same message. The notes of the entry said so already.

## The upstream commits, read
| directory, cause | commit | what it does | verdict |
|---|---|---|---|
| guzzle, `guzzle-interim-response-timeout-margin` | 74a0974f260, #4112, 12-08 | below | **the fix** |
| sentry-php, `sample-rand-rounds-to-one` (sen-02) | 250c78be406, release 5.0.0, 12-10 | the test moves from hubs to scopes; `TransactionMetadata` still does `round(…, 6)`, and the sampler still compares `$sampleRand < $sampleRate` | no fix |
| ux, `ux-icons-live-iconify-network` | 2a2702d503c, #3876, 09-18 | one more icon is expected | no fix |
| same | f866b267272, #4409, 12-02 | the tests join a group `network`; no workflow leaves it out | no fix |
| google-cloud-php, `phpseclib4-random-key-not-loaded` | 2b7de0c8886, #9948, 12-15 | a URL in another test: same class and method name, in the Snippet suite | no fix |
| same | 6384e4450d9, #9956, 12-23 | the mocked response of the test; the key still comes from `KeyPairGenerateTrait`, unchanged. The retry, #9953, is still open | no fix |
| aws-sdk-php, `timer-lower-bound-windows` | d068bcda3a9, #3538, 12-22 | return types on closures; `usleep(1000)` and the minimum stay | no fix |

**guzzle, #4112.** The one failure (job 145949793367, 12-06, Windows, PHP 8.5) ran on the branch of this very pull request, two days before its merge.
- **The code that failed** (9d3290ceed): `readResponseHeaders()` stops when `fgets()` gives nothing, and returns the interim response. The caller then throws only if `Clock::now() >= $deadline`. The test reported that nothing was thrown, so the wait had ended before the deadline.
- **The merged code** throws as soon as the wait ends without a line: `NetworkException` if the connection is closed, `NetworkTimeoutException` otherwise. It no longer asks the clock.
- **Why early:** likely a timer that ends slightly before its time. The same file says that PHP can do so, for a neighbouring case (`TIMER_SLACK_MS`, from #4136). Not reproduced.
- **What stays possible:** if the connection had closed early, the merged code would throw `NetworkException` and the test would still fail. The server stalls for 3 seconds there, so this is unlikely.
- **CI since:** no failure of this test. With one failure in all, that proves little.
- The test now expects another exception, so a new failure would have another message, and be another entry.

## Failures that could not be placed
- **136 of 142 failed before the merge** of the fix, and none on the fix's own branch, so none is a regression.
- **6 failed after it.** GitHub's compare API says "diverged" for each, which means that the code tested does not hold the fix: guzzle run 44786307821 (#3994); sentry-php runs 36848954533, 36849071005, 36849108835 and 36849120767 (#2222; head and base of each); ux run 36190111726 (#3881; the head only: its base is not on file, but its job runs PHP 8.3, which only `2.x` tests).

## What should change
**The scanner** (for the list that waits for the five full reports):
1. **`upstream-changes` is very slow on a clone without file contents.** Git then fetches the files one at a time: mongodb-odm was stopped after 5 minutes. Fetched together beforehand, its 365 missing files took 1 second, and the 44,595 of google-cloud-php 12 seconds. A command that does it first would make google-cloud-php a normal repository.
2. **On GitHub, a branch named `2.x` counts as the newest one** (`branch_version` reads `2.x` on GitLab only). A fix that exists on `3.x` only, with failures on `2.x`, is then neither "regressed" nor "open on 2.x": nothing shows it. In ux, 4 fixes are in that case (#3881, #3888, #4108, #4403), with 18 failures since, one of them on a backport branch for `2.x`. Their notes know it for two of them, and `2.x` gets security fixes only, so nothing is proposed.
3. **"Cannot place" counts failures older than the merge.** Leaving them out, except on the fix's own branch, would turn 142 into 6.

**The data:** the commands below.

## Proposed changes (commands, for the user's yes)
From the root of the analysis, grouped by directory; `<clone>` is the clone of the repository. All were tried on a copy: afterwards `classify --repo` gives no regression and `upstream-changes` answers "none" in the six directories that have a clone. One status changes: guzzle.

```bash
# ai
S="python3 flaky-scan/flaky_scan.py --dir flaky-scan/ai"
$S annotate 'IntegrationTest::testClearRemovesDocumentsBeyondASingleBatch#0ba78711' --fixed-by 2943 --merged-at 2026-11-14T02:03:06Z --fix-commit main=9b41fdcbe6f --append-notes 'retrofit: the commit of #2943 recorded.'
# aws-sdk-php
S="python3 flaky-scan/flaky_scan.py --dir flaky-scan/aws-sdk-php"
$S annotate 'MiddlewareTest::testCanTime(Successful|Unsuccessful)Handlers#7e59ea45' --all-sigs --append-notes 'read d068bcda3a9: return types on closures only, usleep(1000) and the minimum are unchanged. No fix.'
# google-cloud-php
S="python3 flaky-scan/flaky_scan.py --dir flaky-scan/google-cloud-php"
$S annotate 'StorageObjectTest::testBeginSignedUploadSession@2#032e02b1' --append-notes 'read 2b7de0c8886 (a URL in the test of the same name of the Snippet suite) and 6384e4450d9 (the mocked response): KeyPairGenerateTrait, where the key is made, is unchanged. No fix: #9953 is still open on 2026-12-30.'
# guzzle
S="python3 flaky-scan/flaky_scan.py --dir flaky-scan/guzzle"
$S backfill --repo <clone> --remote upstream --branches 8.3
$S annotate 'testTimeoutRejectsInterimResponsesWithoutFinalResponse#7bbd312f' --status fixed --fixed-by 4112 --merged-at 2026-12-08T12:25:28Z --fix-commit 8.7=74a0974f260 --append-notes 'retrofit: fixed by the pull request that brought the test. Its first version (9d3290ceed) waited for the final response, then compared the clock with the deadline: a wait that ended a little early passed for a response. The merged version throws as soon as the wait ends without a line, whatever the clock says. Read in the code, not reproduced. The test now expects NetworkTimeoutException: a new failure would be another entry.'
$S cause guzzle-interim-response-timeout-margin --confidence likely --mechanism 'readResponseHeaders() of the pull request returned the 103 response when fgets() gave up, and the caller threw only if Clock::now() had reached the deadline: a wait that Windows ends slightly before its timeout left the test with a response and no exception. #4112 as merged throws when the wait ends, without the clock.' --fix-idea 'None: fixed by #4112.'
# phpstan-src
S="python3 flaky-scan/flaky_scan.py --dir flaky-scan/phpstan-src"
$S annotate 'BaselineNeonErrorFormatterIntegrationTest::(testErrorWithTrait#baed1669|testGenerateBaselineAndRunAgainWithIt#a56cbcdc)' --all-sigs --status fixed --cleared 2.4.x=2026-12-25 --why '11 tests failed in both runs of #7530, five of them on SIGTERM, which Windows does not define; inferred for this test, which hides the message. The next commit passed'
# sentry-php
S="python3 flaky-scan/flaky_scan.py --dir flaky-scan/sentry-php"
$S annotate 'GuzzleTracingMiddlewareTest::testTrace@1#24dcfe4b' --append-notes 'read 250c78be406 (release 5.0.0): the test moves from hubs to scopes; TransactionMetadata still rounds to 6 decimals and the sampler still compares sampleRand < sampleRate. No fix.'
# ux
S="python3 flaky-scan/flaky_scan.py --dir flaky-scan/ux"
$S backfill --repo <clone> --remote upstream
$S annotate 'entity stored as a proxy is broadcast on update#256e1e0f' --status fixed --cleared 3.x=2026-11-26 --why 'a commit of #4366 made backslashes literal, so the pages listened to the wrong topic (read in the diff, not run): the three broadcast tests failed in its 6 jobs, and the next commit passed. The race fails at the second submit'
$S annotate 'Icons.Tests.Integration.(Command.(LockIconsCommandTest::test(ForceImport|Import)FoundIcons|WarmCacheCommandTest::testCanWarmCache)|RenderIconsInTwigTest::testRenderAliasIcons)#' --all-sigs --append-notes 'read 2a2702d503c (one more icon expected) and f866b267272 (the tests join the group network, which no workflow leaves out): they still call api.iconify.design. No fix.'
```
Nothing is proposed for doctrine-extensions, infection, maker-bundle, mongodb-odm, paratest, phpspreadsheet and predis.

## Blockers
None. The two clones to make (aws-sdk-php, phpstan-src) and the missing contents of google-cloud-php went through.

## Limits
- **`classify --repo` checks only what failed again.** "0 regressions" does not say that a fix works: ten were merged since 12-22 (infection #4037, #4044 and #4050, paratest #1188, phpstan-src #7509, predis #1819, #1821 and #1830, sentry-php #2553, ux #4566).
- **`upstream-changes` reads PHP tests of open causes, on the maintained branches.** In ux it sees 1 cause of 12: the others are JavaScript tests or the CI. A fix of the product, of a helper or of the workflow is not seen anywhere.
- **Runs without a log** are placed by the branch tip, not by the commit tested: most of ux (356 of 477 pull-request runs), maker-bundle and guzzle.
- **ai:** no clone, so nothing was checked by commit. By date, the 9 failures of the entry of #2943 are of 11-10 to 11-13, before its merge (11-14), and none came since.
- **Logs read:** seven for the regressions, three of them fetched from GitHub, and the one of guzzle.
