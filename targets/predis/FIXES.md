# Finished fixes: predis/predis

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| pd-04 | `ACL_Test::testSetModuleCommandPrivileges`, `testSetModuleCategoryPrivileges`, `CLIENT_Test::testSetInfoToCurrentClientConnection` (Relay suite) | main | already fixed upstream, [predis/predis#1832](https://github.com/predis/predis/pull/1832), 2026-12-26 | Not flaky: red since the Relay nightly of 2026-12-25. Test-only: the connection is looked up by its ID, the ACL tests leave the Relay suite and now check every grant. `main` red just before the merge, green on it. `repro/relay-064-client-tracking` |
| pd-03 | `SADDEX_Test::testAddsMembersWithExpiration` (Relay suite) | main | merged 2026-12-26, [predis/predis#1830](https://github.com/predis/predis/pull/1830) | Test-only: Relay served its cached set until Redis deleted the expired members; the test now reads with the Relay cache disabled. |
| pd-02 | `HPEXPIREAT_Test::testHashExpiresCorrectlyWithFlags` (and the other expiry tests of the same cause) | main | merged 2026-12-24, [predis/predis#1821](https://github.com/predis/predis/pull/1821) | Expiries built from `time()` became equal or past when the second changed; read the clock once per test and leave more margin. |
| pd-01 | `FTHYBRID_Test::testHybridSearchQueryWithCombineScoreAliases` (and its sibling `…WithVsimScoreAliases`, same flaw, not seen in CI) | main | merged 2026-12-23, [predis/predis#1819](https://github.com/predis/predis/pull/1819) | The text query vector overflowed every distance, so all items tied; query with a real vector. `repro/fthybrid-query-vector` |
