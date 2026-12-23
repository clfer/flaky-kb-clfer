# fix-55: HttpClientTestCase::testNotATimeout, testPauseLongerThanTimeout

- Board records: `fix-55` (7.4) and `fix-55-82` (8.2, `NativeHttpClientTest::testBackpressureDuringInterleavedRequests`) · cause: `httpclient-testserver-restart-race` (the slug keeps the first, wrong guess) · repository: `symfony/symfony`
- CI failures, Windows only:
  - `fopen(http://127.0.0.1:80x7/…): Failed to open stream: HTTP request failed!` (Native): [157764955091](https://github.com/symfony/symfony/actions/runs/51092218171/job/157764955091) (`testNotATimeout`), 134162274157 (`testPauseLongerThanTimeout`), 149120212434, 149150303471, 137645687913, 151728653490 (backpressure; the last one with `/body`, the others with `/chunked`).
  - `Idle timeout reached for "http://localhost:8057/"` in `testPauseLongerThanTimeout`: Amp 3 times before #68211 (11-16) and 6 times after it (12-08..12-16), Curl once (150661575544).

## Intent
- `testNotATimeout`: the time the caller spends outside the client is not idle time. `testPauseLongerThanTimeout` (91b201cfb85, "Fix retry delays longer than the idle timeout"): neither is a pause.
- `testBackpressureDuringInterleavedRequests` (2c58d420cb4): a response whose read-ahead is limited is still drained, so that the next queued request can run, and loses no data. The timeout of that request only stops a deadlock.

## Mechanism
The test server (`php -S`) gets no CPU for longer than the request's timeout (0.9 s, 0.5 s, 2 s). PHP reports a read timeout before the first response line as `HTTP request failed!`. In both scans, every such message comes from a request with a short explicit `timeout` or `max_duration`.

The first hypothesis, `TestHttpServer::start()` finding the old server still alive, is refuted: port 8057 is not restarted before those tests, and the backpressure test fails on a later request (line 84), not on the first one.

Measured on the fork's `windows-2022` runners, upstream job copied, nothing injected (`loop` = the tests looped beside the full `src\Symfony` run; `ci` = the upstream step as is):

| test | limit | loop: over the limit | slowest | ci |
|---|---|---|---|---|
| `testNotATimeout` (run [51392575608](https://github.com/clfer/symfony-fork/actions/runs/51392575608), 7.4, timeouts raised to 30 s) | 0.9 s | 4/114 | 2.59 s | 0/12 |
| `testPauseLongerThanTimeout` (same run) | 0.5 s | 1/114 | 1.47 s | 0/8 |
| backpressure (run [51392728483](https://github.com/clfer/symfony-fork/actions/runs/51392728483), 8.2) | 2 s | 1/130 | 4.15 s | 0/8 |

In the 4.15 s sample the server received the request 4.157 s after the client started it, CPU at 100%, processor queue 20-33. That sample passed although it was over the limit: the client was starved as well. The CI message itself was not seen on the fork.

## Deterministic repro
`stall-once-74.patch` (first answer of each path 1.3 s late) and `stall-next-82.patch` (the later request 2.5 s late):

    git apply <kb>/repro/httpclient-test-server-stalls/stall-once-74.patch
    ./phpunit src/Symfony/Component/HttpClient/Tests/NativeHttpClientTest.php --filter 'testNotATimeout|testPauseLongerThanTimeout'

Expected: before the fix both fail with the CI message, on Native, AsyncDecorator, Curl and Amp; after it they pass. A 0.4 s stall passes before the fix, 0.7 s fails. Run each time in a fresh container, or delete `/tmp/stall*`.

## Fix and verification
- 7.4, branch `fix-httpclient-test-server-stalls`: up to 3 attempts when the request times out, in the shared `HttpClientTestCase`. Longer constants would add about 2.5 s to each test and client. No assertion changed.
- 8.2, branch `fix-native-backpressure-next-timeout`: 30 s instead of 2 s, extended on 2026-12-23 to the two other backpressure tests with the same 2 s guard: `AmpHttpClientTest::testBackpressureReleasesAResponseWhenAnotherResponseIsSelected` (7 idle timeouts on Windows, 11-27..12-22, cause `httpclient-amp-backpressure-release-idle`) and `testBackpressureAllowsOutOfOrderResponseConsumption` (Amp version tagged `transient-on-windows` by #68183, tag kept). `stall-next-82.patch` fails all three before, none after (Native, Curl, Amp). The delay was measured on Native only; on Amp it could also be the DNS lookup. No assertion changed.
- Mutations, failing on base and on the fix: a pause counted as idle time, the caller's time counted as idle time (4 clients each); a limited response never drained (8.2, fails after 30 s, on Native, Curl and Amp).
- Independent reviews (2026-12-23): GREEN for 7.4 at 4483cc9837e, for the first, one-test version of 8.2 at 21c809a5f38, and for the three-test version at 7bb8053e9bf. The 7.4 fix was not run on Windows.
- Known local failure: `testMaxConnectDuration` on 8.2 (Native, Curl, AsyncDecorator) on the laptop, also without the fix.

## Windows run of the 8.2 fix (30 s, `transient-on-windows` removed)
Fork run [51424242373](https://github.com/clfer/symfony-fork/actions/runs/51424242373), 8 `loop` and 4 `ci` jobs: no failure, slowest answer 0.71 s (Amp AllowsOutOfOrder, 95 samples), 0.27 s (Amp Releases, 95), 0.61 s (Native AllowsOutOfOrder, 95), 0.29 s (Native DuringInterleaved, 190). It does not show that the group can go: only 19 of the 91 looped Amp AllowsOutOfOrder samples ran with the CPU at 95% or more, no stall over 1 s happened, and 2 s would have passed too.

## Not this cause: Amp timeout tests in the low-deps job
Cause `httpclient-released-contracts-margin`. `The request was not processed and can be safely retried` and `connection refused` on 8067/8077 are only the destructors of the other responses, after the test stopped its servers. Read the end of the exception chain: `TransportExceptionInterface expected` in `vendor/symfony/http-client-contracts` v3.4.4, a 0.25 s timeout against the 0.3 s endpoint. #68514 fixed it in the monorepo, but no contracts release has it (up to v3.8.1).
