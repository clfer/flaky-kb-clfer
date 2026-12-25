# Finished fixes: guzzle/guzzle

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| gz-02 | `CurlMultiHandlerTest::testSendsRequest`, `testMultiplexNoneFailsClosedWhenFreshConnectCannotBeApplied`, `testDoesNotTransferANonPrintableAsciiUriHost` | 8.9 | already fixed upstream, [guzzle/guzzle#4242](https://github.com/guzzle/guzzle/pull/4242), 2026-12-17 (9.0 too; not on 7.19 nor 8.8) | Test-only: abandoned transfers no longer use the response queue. All 4 failing jobs ran commits without it; replaying their random seeds shows a test it rewrites 1 to 5 tests before each failure |
| gz-01 | `StreamHandlerTest::testTimeoutRejects(Streamed)ResponseWhenHeadersExceedDeadline` | 8.6 | rejected: [guzzle/guzzle#4109](https://github.com/guzzle/guzzle/pull/4109) closed unmerged 2026-12-05, replaced by the maintainer's [guzzle/guzzle#4110](https://github.com/guzzle/guzzle/pull/4110), merged the same day | The server ends its headers at the test's own 0.8 s deadline (`PATTERNS.md`) |
