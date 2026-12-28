# Finished fixes: paratestphp/paratest

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| pt-01 | `WrapperRunnerTest::testWrapperRunnerHandlesBatchSize` | 7.x | merged 2026-12-27, [paratestphp/paratest#1188](https://github.com/paratestphp/paratest/pull/1188) | Test-only: a slow worker let the other fill its batch early; the fixture's workers now wait for each other. `repro/batch-size-worker-race` |
