# fix-54: ProcessTest::testTimeoutWhenInputStreamOnEmptyProvidesNoInput

- Board record: `fix-54` · entry ids: `Symfony\Component\Process\Tests\ProcessTest::testTimeoutWhenInputStreamOnEmptyProvidesNoInput#9388e36c` and `#3372f983` (cause `process-onempty-timeout-includes-start`) · repository: `symfony/symfony` · base branch: `7.4` (the test is also on 8.1, 8.2, 8.3)
- CI failures, 9 in 9 runs since 2026-12-16, all Windows `x86 / minimal-exts / lowest-php`:
  - 6 × `Failed asserting that two strings are identical.` (`'ping'` expected, `''` got), e.g. job 157618406323 (7.4, `ProcessTest.php:1576`);
  - 3 × `ProcessTimedOutException: … exceeded the timeout of 0.5 seconds.` from `Process::start()`, e.g. job 158015317101 (8.3, `Process.php:451`).

## Intent
An `onEmpty` callback that provides no input (empty iterator, empty generator, `''`, `null`) must give control back to the process loop instead of being called again in a busy loop: the input written before still reaches the child, whose output is read, and the process timeout still ends the wait. Source: ea259160873 (symfony/symfony#69498), which fixed `InputStream::getIterator()` and added the test.

## Mechanism
`setTimeout(0.5)` is called before `start()`, and `Process::checkTimeout()` counts from `start()`'s first lines. The 0.5 s thus hold `proc_open()`, the start of php, the read of `ping` and its echo.
- php slower than 0.5 s to echo: `wait()` times out as the test expects, but `getOutput()` is still `''`.
- `proc_open()` and the first status read slower than 0.5 s: the `checkTimeout()` at the end of `start()` throws, outside the test's `try`.

Fingerprint in the logs: the stack of the second message goes through `Process::start()`; the first has an empty output although the timeout was thrown. The logs do not show how long the child took to start.

## Deterministic repro
`inject.patch` (in this directory, 7.4) adds two env-driven delays in µs: `FLAKY_CHILD_DELAY` (the child sleeps before its code) and `FLAKY_START_DELAY` (in `start()`, before its last status update).

    git apply <kb>/repro/process-onempty-timeout/inject.patch
    WD=$PWD <kb>/php84.sh env FLAKY_CHILD_DELAY=700000 php ./phpunit src/Symfony/Component/Process/Tests/ProcessTest.php --filter testTimeoutWhenInputStreamOnEmpty
    WD=$PWD <kb>/php84.sh env FLAKY_START_DELAY=700000 php ./phpunit src/Symfony/Component/Process/Tests/ProcessTest.php --filter testTimeoutWhenInputStreamOnEmpty

| Injection | Before | After |
|---|---|---|
| none | 4/4 pass | 4/4 pass |
| child 0.2 s, or `start()` 0.2 s | 4/4 pass | 4/4 pass |
| child 0.7 s | 4/4 fail, `'ping'` expected, `''` got | 4/4 pass |
| `start()` 0.7 s | 4/4 fail, `ProcessTimedOutException` from `start()` | 4/4 pass |

## Fix and verification
Branch `fix-process-onempty-timeout` (test-only, one file): `start()`, then `waitUntil()` the first output, then a timeout set to the time already elapsed plus 0.5 s. A plain `setTimeout(0.5)` after `waitUntil()` would pass too, but on a slow start `wait()` would time out at once, without the idle wait that the test is about.
- Assertions removed, weakened or moved: none. The start of the child is now bounded by the default 60 s.
- Mutations, each fails the fixed test: `InputStream` before ea259160873 (`The onEmpty callback is called in a busy loop.` on the empty iterator and the empty generator, the two cases that commit fixed; the same 2 of 4 as before the fix, also with a 0.7 s child delay); `checkTimeout()` stops the process without throwing (4/4, `A ProcessTimedOutException should have been thrown.`); the written input is dropped (`null` case run: timeout of 60 s in `waitUntil()`, so this regression takes 60 s per case to report instead of 0.5 s).
- Process suite on 7.4 (`sf-php84`): 233 tests, 1 failure, `testWaitStoppedDeadProcess`, the same on unmodified 7.4.
- Merges cleanly into 8.1, 8.2 and 8.3.
- Independent reviewer (2026-12-23): GREEN. Its own runs also pass with a 5 s child delay; lost input fails 4/4; a busy loop on `null` is caught.
- Not checked: a Windows run.

## Links
- Pattern row (`targets/symfony/PATTERNS.md`): the `'ping'` row.
- PR text: `pr-body.md` (`XXX`: the review page, on the board).
- Same mechanism: fix-42 (`repro/process-iterator-tests-bounds`).
