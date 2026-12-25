# Flaky-test patterns: guzzle/guzzle

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Expected ResponseTimeoutException` in guzzle `StreamHandlerTest::testTimeoutRejects(Streamed)ResponseWhenHeadersExceedDeadline`, Linux, 2026-10-17..11-22 | `/guzzle-server/drip-timeout-headers` ends its header block on its 8th `setInterval(100)` tick, 0.8 s after receiving the request, the same as the test's 0.8 s deadline (set before `fopen()`); the overrun is only connect latency + timer lateness (2.6-6.6 ms measured), and libuv's ms loop clock lets each tick fire up to ~1 ms early. 99 ms ticks: 10/10 failures (gz-01) | test-only: a timing margin the test asserts must be real, not ms-level: queue a longer header block with `Server::enqueueRawByteParts` (gz-01) |
| `Failed asserting that 500 is identical to 200.`, or a plain `GET /` in `Server::received()` where `[]` is expected, in guzzle `CurlMultiHandlerTest` (`testSendsRequest`, `testMultiplexNoneFailsClosedWhenFreshConnectCannotBeApplied`, `testDoesNotTransferANonPrintableAsciiUriHost`), Linux, 2026-11-20..12-17 | likely: an earlier test cancels or closes a transfer whose request is already on the wire; the shared node server reads it after the next test's `flush()` and `enqueue()`, so it takes that response or is recorded (gz-02). In all 4 failing jobs the seed replay shows such a test 1 to 5 tests before | already fixed upstream on 8.9 and 9.0, test-only, by #4242 (0b325afd, 2026-12-17): abandoned transfers request `guzzle-server/read-timeout`, which never touches the queue. 7.19 and 8.8 do not have it. Lesson: PHPUnit's `Random Seed` in the job log gives the exact order: rebuild the suite at the failing SHA, `mt_srand(<seed>)`, `TestSuiteSorter::reorderTestsInSuite()`, check the test count against the job's, and read which tests ran before the failure |
