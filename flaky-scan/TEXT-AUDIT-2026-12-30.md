# Agent-facing text: what became code, what earns its context (2026-12-30)

Trial piece `rules`. The current sizes: `python3 flaky-scan/check_text.py --sizes`.

## What the past sessions show
458 transcripts, 33,553 tool calls, copies of forked sessions removed; and the 538 commits since 2026-12-22. Observed, not controlled: the groups also differ by date.

| rule | broken | now |
|---|---|---|
| board times come from the clock | off by over 5 min: 175 of 382 writes without the rule in context, 19 of 275 with it | `board/record.py`, by a hook |
| `summary` of 20 words at most | 30 of 613 | the same |
| `review_url` with its title and sharing | 18 of 69 (some before the rule) | the same |
| `ifVersion` on an update | 0 of 738 | short text: it holds |
| no upstream reference in a commit message | 7 of 538 commits | git hook |
| `[A]` and `[T]` commits apart | 1 of 538 | git hook |
| identity, unsigned, no session line | 0 of 538 | git hooks, `commits.py fix-branch` |

**A contradiction the prose hid.** The refresh skill said that any failed check is `ci-failed`, the Google checklist that `multi-approvers` only waits for approvals. The morning runs of 2026-12-28 and 2026-12-30 were not counted for the piece `morning` because of it. Now one line of `pr-rules.json`.

**The refresh's table as code.** Replayed on 330 past status lines: 288 comparable, 274 with the stage the session wrote. The 14 others: 4 are that Google check, the rest lines read again later, an unfinished refresh, an older workflow, and a PHPUnit pull request (another board). The past lines do not name the failed check, so the Google rule is shown by a unit test only.

## Controlled runs
38 runs on Sonnet, one small task each, scored by script then read. "Without" still had `CLAUDE.md` in context, so its rules could not be tested this way. 3 or 4 runs an arm show a large effect only.

| passage (tokens) | without | with | code in its place | verdict |
|---|---|---|---|---|
| board write rules (500) | 0 of 3 valid, all on the stage's name | 3 of 3 | 3 of 3 | code |
| refresh table (1,800) | 14, 13, 14 of 16 | 16, 16, 16 | 16, 16, 16 | code: as right, without the text |
| "Order-dependent" needs a random order in the log (50) | 0 of 3: called a state leak from the job's name | 3 of 3 | — | **keep**: the best value of all |
| Test intent (290) | 4 of 4 reliable, but a regression hangs the test | 4 of 4 reliable, a regression fails it cleanly | — | **keep** |
| A root cause stays "likely" (45) | 3 of 3 hedged | 3 of 3 hedged | — | no effect seen; a user decision, kept |

Not tested: every other passage. No claim is made about them.
