# Finished fixes: predis/predis

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| pd-02 | `HPEXPIREAT_Test::testHashExpiresCorrectlyWithFlags` (and the other expiry tests of the same cause) | main | merged 2026-12-24, [predis/predis#1821](https://github.com/predis/predis/pull/1821) | Expiries built from `time()` became equal or past when the second changed; read the clock once per test and leave more margin. |
| pd-01 | `FTHYBRID_Test::testHybridSearchQueryWithCombineScoreAliases` (and its sibling `…WithVsimScoreAliases`, same flaw, not seen in CI) | main | merged 2026-12-23, [predis/predis#1819](https://github.com/predis/predis/pull/1819) | The text query vector overflowed every distance, so all items tied; query with a real vector. `repro/fthybrid-query-vector` |
