# fix-70: AsyncDecoratorTraitTest::testPauseBeforeTheRequestIsSent

- Board record: `fix-70` · cause: `httpclient-pause-before-send-slow` · entry id: `Symfony\Component\HttpClient\Tests\AsyncDecoratorTraitTest::testPauseBeforeTheRequestIsSent#2a89d83a` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures: 8 in the pull request scan and 2 on 8.2 (2026-10-20, one of them `AmpHttpClientTest`), all in the Windows job `x86 / minimal-exts / lowest-php`. Four on 2026-10-21, on code without symfony/symfony#67246 (the limit was 3 s for five requests). Four with it: jobs 137499108583 (1.153 s), 144355434561 (0.925 s), 161044619401 (0.973 s), 161773596189 (0.958 s):
  `Failed asserting that 0.9729683 is less than 0.9.`

## Intent
A request paused before it is sent goes out when its pause ends. Before f650438b7b4 (symfony/symfony#67223, which added the test), `NativeHttpClient` ignored the pause of an unsent request and slept its whole select timeout, up to 1 s.

## Mechanism (likely)
`NativeResponse::select()` waits for the end of the pause with `usleep()`. While `src\Symfony` runs next to the HttpClient suite, Windows gives the sleeping process the CPU back late: the client asks for 0.1 s and gets up to 6.4 s, for several requests in a row. When it happens five times in a row, the fastest of five is late too.

Measured on `windows-2022`, PHP 8.2.0 x86, 7.4, with `pause-probe.php`:

| | requests | sent more than 0.1 s late | more than 0.9 s late |
|---|---|---|---|
| idle runner (2 runs, 8 jobs) | 2880 | 0 | 0 |
| next to the `src\Symfony` run, [52968741590](https://github.com/clfer/symfony-fork/actions/runs/52968741590) | 4750 | 308 | 93 |
| the same, with each sleep logged, [52969766288](https://github.com/clfer/symfony-fork/actions/runs/52969766288) | 2115 | 288 | 99 |

- The server is not the main cause: in the first run, under load, the 99th percentile of a raw connection is at most 0.031 s and that of its answer 0.028 s.
- 227 requests were sent more than 0.2 s late in the second run. For 226 of them the client had asked for the right sleep, and for 216 most of the delay was inside the sleep.
- The CI failure itself was not reproduced on Windows: six groups of five were all slow, but their fastest request took 0.44 to 0.80 s, under the limit. The original test was not looped there.

## A product race, apart from this fix
The 227th late request was sent after 1.103 s: `usleep(0.09998)` came back after 0.0994 s (a sleep can end one clock tick early on Windows), and the pause then ended between `perform()`, which still saw it running, and `select()`, which saw it over, found no handle, and slept its whole timeout of 1 s. `race-between-perform-and-select.patch` widens that window: the original test fails with 1.12 s. It cannot give 0.93 to 0.97 s, and it is too rare to hit five requests in a row, so it does not explain these failures. Not fixed here; fixed apart in fix-71 (`repro/native-pause-race`).

## Deterministic repro
On upstream's 7.4, without the fix:

    git apply <kb>/repro/httpclient-pause-before-send/late-sleeps.patch
    ./phpunit src/Symfony/Component/HttpClient/Tests/AsyncDecoratorTraitTest.php --filter testPauseBeforeTheRequestIsSent

Expected: `Failed asserting that 0.97… is less than 0.9.`

With the fix, `real-stall-under-mocked-clock.patch` (each sleep of the client also lasts 1.5 s of real time): passes, in 1.6 s.

## Fix and verification
Branch `fix-httpclient-pause-before-send`, test-only: `NativeHttpClientTest` overrides the test and runs it on the clock mock of the PHPUnit bridge (`#[TimeSensitive]`, once for the test's namespace and once for `NativeResponse`'s). The clock moves only by what the client asks to sleep.

- `mutation-pause-ignored.patch` (f650438b7b4 undone): fails with `1.0 matches expected 0.1`, both classes.
- `mutation-pause-ends-early.patch`: fails with `0.05… matches expected 0.1`. The old test had no lower bound.
- Windows, next to the `src\Symfony` run, [52972092925](https://github.com/clfer/symfony-fork/actions/runs/52972092925): 0 failures in 298 rounds of both classes, then the whole HttpClient suite passes.
- No longer checked: that the operating system wakes the client in time, which is not the client's work.
- `CurlHttpClient` and `AmpHttpClient` keep the test in real time. On the mocked clock, curl waits forever: it sleeps inside libcurl, so the clock does not move.

First version, reviewed green then replaced on the user's request: repeat the request until one is on time, 20 times at most. It kept the intent, but still measured the runner, and took 20 s to fail on the real bug instead of 0.1 s.

Merge-up: on 8.2 and 8.3, one conflict in the imports: keep `NativeResponse`, drop `PhpExecutableFinder`. The resolved test passes on 8.3 in both classes.
