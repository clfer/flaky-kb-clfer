# fix-65: GuzzleHttpHandlerTest::testDelayOptionPausesResponse

- Board record: `fix-65` · entry id: `Symfony\Component\HttpClient\Tests\GuzzleHttpHandlerTest::testDelayOptionPausesResponse#cd2a78aa` · cause `httpclient-guzzle-delay-lower-bound` · repository: `symfony/symfony` · base branch: `8.1`
- CI failures, all `Failed asserting that N is equal to 40 or is greater than 40.` in the Windows job `x86 / minimal-exts / lowest-php` (PHP 8.4.1):

| date | source | job | N (ms) |
|---|---|---|---|
| 2026-09-13 | PR run | 103734024500 (log expired) | 39.75 |
| 2026-10-12 | 8.2 push | 114875845624 | 38.75 |
| 2026-10-22 | PR run | 119699594992 | 36.84 |
| 2026-11-30 | 8.2 push | 141870800773 | 38.26 |

## Intent
`GuzzleHttpHandler` honors Guzzle's `delay` option (milliseconds): the response does not arrive before about that time. The test came with the handler (62f4e275e7c). With `MockHttpClient` it covers the handler's `usleep()` fallback.

## Mechanism
`MockResponse` exposes no `pause_handler`, so `GuzzleHttpHandler` calls `usleep(50000)` (`GuzzleHttpHandler.php:163-170` on 8.1). On Windows `usleep()` is a relative waitable timer, which can end up to one system clock tick (15.6 ms) early (`repro/tui-short-sleep-windows`). The test leaves 10 ms. The fingerprint is the measured value itself: all four lie between 34.4 ms (50 ms less one tick) and 40 ms; a stall would make them longer. The handler does not shorten the delay.

## Deterministic repro
`windows-usleep.php` makes the product's `usleep()` end `EARLY_MS` early. Load it with an ini file holding `auto_prepend_file=<path>/windows-usleep.php`, in a directory given by `PHP_INI_SCAN_DIR=:<dir>`:

    EARLY_MS=13 PHP_INI_SCAN_DIR=:<dir> php ./phpunit src/Symfony/Component/HttpClient/Tests/GuzzleHttpHandlerTest.php

**Run the whole class.** Alone, the test does not fail: its measured time then includes about 19 ms of class loading, which earlier tests do in CI.

| `EARLY_MS` | before the fix | after the fix |
|---|---|---|
| 0, 5 | 6/6 pass | 6/6 pass |
| 11 | 2/3 fail (39.5 ms) | 3/3 pass |
| 13 | 3/3 fail (37.5-37.6 ms) | 3/3 pass |
| 15.6 | 3/3 fail (34.9-35.0 ms) | 3/3 pass |

## Measured on Windows
[Run](https://github.com/clfer/symfony-fork/actions/runs/51631041918) of 2026-12-24 on the fork branch `ci-repro-fix65`: `windows-2022`, PHP 8.4.1 x86, same setup as the failing job, nothing injected; the test class in a loop.

| machine | before the fix | after the fix |
|---|---|---|
| idle | 1/431 runs fail: **38.23 ms**, this test, the CI message | 0/383 |
| 2 busy processes per core | 0/9 | 0/9 |

- The natural failure confirms the mechanism's fingerprint. At about 1 in 400, 0/383 does not prove the fix by itself: the injected repro does.
- A separate probe on the same runners did not catch an early 50 ms sleep: 1551 idle sleeps, shortest 50.13 ms, median 62.5 ms. So the early end is rarer here than in fix-49's run (shortest 35.6 ms); what triggers it is not explained.
- 200 ms sleeps, idle: 546, shortest 199.95 ms.

## Fix and verification
Branch `fix-guzzle-delay-lower-bound` (8.1), test-only: delay 50 → 200 ms, bound 40 → 160 ms, `hrtime()` instead of `microtime()`.

- The bound stays at 80% of the delay; the margin grows from 10 to 40 ms, more than two ticks. A bound of 25 ms for the same 50 ms delay (triage's idea) also absorbs a tick, but checks only half of the delay, and the test alone already takes about 19 ms with the delay ignored.
- No assertion removed.
- Mutations, each failing the old and the fixed test: `delay` ignored; `delay` read as microseconds.
- HttpClient suite on 8.1, PHP 8.4 (IPv6 and `testUnixSocket` left out): 1876 tests, 3 failures, all `testMaxConnectDuration` (Async, Curl, Native). They come and go on this laptop, whose network sometimes refuses `10.255.255.1` at once; the Async and Curl ones also failed on the unmodified base.
- Independent review: GREEN on db30214ba96 (2026-12-24). Its own runs: base 8/8 fail and fix 8/8 pass with the sleep 13 or 15.6 ms short. It also halved the delay: the fixed test fails, the old one passed when run alone.

## Links
- `targets/symfony/PATTERNS.md`, row `… is equal to 40 or is greater than 40.`
- PR: not opened yet
