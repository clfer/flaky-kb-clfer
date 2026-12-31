# fix-69: NativeHttpClientTest::testIdleTimeoutBeforeTheEndOfTheHeadersIsATransportError

- Board record: `fix-69` · cause: `httpclient-headers-idle-timeout` · repository: `symfony/symfony` · base branch: `7.4`
- Also run by `AsyncDecoratorTraitTest`, which extends the class.
- CI failures: 13 in the two scans, 2026-12-10 to 2026-12-30, all in the Windows job `x86 / minimal-exts / lowest-php`, on the four data sets. For example [163222264669](https://github.com/symfony/symfony/actions/runs/52737524088/job/163222264669) (8.2):
  `Failed asserting that exception message 'fopen(http://127.0.0.1:65431/): Failed to open stream: HTTP request failed!' contains 'Idle timeout reached for "http://127.0.0.1:65431/".'.`
- On 8.3 the address ends with `?token=REDACTED` since symfony/symfony#68884, hence a second signature.

## Intent
When the server sends the start of a response, then stays silent with the connection open before the headers end, the client fails with "Idle timeout reached". Before 71730c981a7 (2026-12-08, which added the test), it returned a response with truncated headers, or followed the redirect.

## Mechanism (likely)
`NativeResponse::open()` reads the headers inside `fopen()`. A timeout after the first line gives an open stream with `timed_out`, which the client reports as its idle timeout. A timeout before the first line makes `fopen()` itself fail, with PHP's own message.

The reply comes from a separate process, `Fixtures/respond-and-close.php`, which has to accept the connection, read the request and write within the client's 0.5 s. On the loaded Windows runner, test servers were measured up to 4.1 s late (`repro/httpclient-test-server-stalls`).

A client late by less than the server's 5 s is harmless: once the reply is there, `fopen()` reads it.

## Deterministic repro
On upstream's 7.4, without the fix:

    git apply <kb>/repro/httpclient-headers-idle-timeout/stall-server.patch
    STALL=0.6 ./phpunit src/Symfony/Component/HttpClient/Tests/NativeHttpClientTest.php --filter testIdleTimeoutBeforeTheEndOfTheHeaders

(`DOCKER_OPTS="-e STALL=0.6"` with `php84.sh`.) 0.4 s: 4/4 pass. 0.6 s: 4/4 fail with the CI message. Same for `AsyncDecoratorTraitTest`.

## Measured on Windows, nothing injected
Fork run [52887859602](https://github.com/clfer/symfony-fork/actions/runs/52887859602), 7.4, PHP 8.2.0 x86, six jobs: a copy of the upstream job where the original and the fixed test run in turn, both classes, next to the full `src\Symfony` run. 68 PHPUnit runs of 4 data sets each:

| test | failures | messages |
|---|---|---|
| original | 2 in 272 | 1 `HTTP request failed!` (data set 3), 1 `Connection closed before the end of the response headers` (data set 1), both `AsyncDecoratorTraitTest` |
| fixed | 0 in 272 | |

The second message is another weak point of the original test, not seen in the scans: likely the client stalled until the server closed the connection, 5 s after its reply. In the fixed test nothing closes it. 0 in 272 is too few to prove the fix on its own. The job's `FIX69 RESULT` line counts 0 failed data sets, because its pattern expects PHPUnit 13's names: count in the uploaded `hc-*.log`.

## Fix and verification
Branch `fix-httpclient-headers-idle-timeout`, test-only. The test holds the server socket and replies from `on_progress`, which PHP calls once connected, before the request is sent and the response read. `testNoticeWhileSendingTheRequestIsATransportError` already accepts its connection there (skipped on Windows, for another reason). No other process has to be on time.

- `stall-in-fixed-test.patch`, `STALL=3` (3 s before the reply and 3 s after): 4/4 pass on both classes.
- `mutation-timeout-not-an-error.patch`: 4/4 fail on both classes, before and after the fix.
- `mutation-timeout-option-ignored.patch`: (20 s instead of 0.5 s) failed the old test, whose server closed the connection after 5 s; no longer noticed by this one. `NativeHttpClientTest::testTimeoutOnAccess` fails with it.
- No assertion changed.

Not chosen: a longer timeout, which each of the 8 runs would wait in full, and which a longer stall would still beat; a retry as in fix-55, since here the same exception class is the expected result.

Merge-up: clean on 8.1. On 8.2 and 8.3, keep the methods those branches added before `startRespondAndCloseServer()` and drop its `$delay` parameter; on 8.3, also keep `?token=secret` in the request and `?token=REDACTED` in the message (resolved version run on 8.3: 4/4 pass on both classes).
