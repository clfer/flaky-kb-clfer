# fix-64: ProcessTest::testIdleTimeoutNotExceededWhenOutputIsSent

- Board record: `fix-64` · entry ids: `Symfony\Component\Process\Tests\ProcessTest::testIdleTimeoutNotExceededWhenOutputIsSent#5036ef12` and `#ee3ddfce` (cause `process-idle-timeout-startup-stall`) · repository: `symfony/symfony` · base branch: `7.4` (same test on 8.1 and 8.2)
- CI failures, 4, all Windows `x86 / minimal-exts / lowest-php`:
  - 3 × `A general timeout is expected.`: jobs 109095079977 (8.1, 2026-09-28), 109612753309 (PR run, 2026-09-29), 151967554631 (7.4, 2026-12-14, after the parallelism cap of #68211);
  - 1 × `ProcessTimedOutException: … exceeded the timeout of 1 seconds.`: job 112700195873 (8.1, 2026-10-07).

## Intent
Output sent by the process must reset the idle timeout, also while `wait()` runs: a process that keeps printing for longer than its idle timeout is stopped by the general timeout, not by the idle one, and the exception says so. Source: symfony/symfony#8651 (2013), which added the idle timeout and this test: one output per second for 5 s, idle timeout 3 s, general timeout 5 s.

## Mechanism
`Process::checkTimeout()` checks the general timeout first (counted from `start()`), then the idle one (counted from the last output read). The test had 1 s and 0.5 s, the first set before `start()`.
- **Stall after the first output:** 0.5 s or more without output read, seen before the general second ends, exceeds the idle timeout first. Either the child or PHPUnit can be the one that stalls.
- **Slow `start()`:** its last `checkTimeout()` throws when the start took over 1 s, outside the test's `try`. Fingerprint: the CI stack is `Process.php:1238`, `Process.php:422` (end of `start()`), `ProcessTest.php:978` (the call to `start()`).

The triage said that the 1 s is exceeded in the polling loop. It is not: `getOutput()` checks no timeout. A child that is only slow to print its first output passes (row "child starts" below).

The logs do not show which process stalled, nor for how long: runner load is likely, not proven.

## Deterministic repro
`inject.patch` (in this directory, 7.4) adds env-driven delays in µs: `FLAKY_START_DELAY` (in `start()`, before its last status update), `FLAKY_CHILD_DELAY` (the child sleeps before its code), `FLAKY_PARENT_STALL` (at the start of `wait()`), `FLAKY_CHILD_STALL=<at>,<length>` (the child stops printing once, `<at>` after its start).

    git apply <kb>/repro/process-idle-timeout-output/inject.patch
    WD=$PWD <kb>/php84.sh env FLAKY_PARENT_STALL=700000 php ./phpunit src/Symfony/Component/Process/Tests/ProcessTest.php --filter testIdleTimeoutNotExceeded

One run per row and side, on Linux:

| Injection | Before | After |
|---|---|---|
| none | pass | pass |
| child starts 0.7 s or 1.5 s late | pass | pass |
| `start()` 0.7 s late | pass | pass |
| `start()` 1.2 s late | fail, `exceeded the timeout of 1 seconds` from `start()` | pass |
| parent stalls 0.4 s | pass | pass |
| parent stalls 0.6 s or 0.8 s | fail, `A general timeout is expected.` | pass |
| parent stalls 1.05 s | pass (general timeout first) | **fail**, `A general timeout is expected.` |
| parent stalls 1.5 s | pass | pass |
| child stalls 0.4 s, at 0.02 s | pass | pass |
| child stalls 0.7 s, at 0.02 s or 0.3 s | fail, `A general timeout is expected.` | pass |
| child stalls 1.5 s, at 0.02 s | fail, same | **fail**, same |
| child stalls 1.5 s, at 0.3 s | fail, same | pass |

## Fix and verification
Branch `fix-process-idle-timeout-output` (test-only, one file). Both timeouts are set after the first output: idle 1 s, general 1.1 s after that output.
- **What remains:** a stall of 1 s or more that starts within 0.1 s of the first output still fails the test (bold rows). Before: 0.5 s or more, starting within about 0.45 s. Removing it completely would mean not testing the output read by `wait()`. The test takes about 1.1 s, as before.
- **Assertions removed or weakened:** none. The exceeded timeout is compared with the computed value instead of 1.
- **Mutations**, each fails the test before and after the fix with `A general timeout is expected.`: output never resets the idle time; only the first output does; output read by `wait()` does not; the idle timeout is counted from the start of the process. On Windows `wait()` looks only every 0.2 s, so it can step over the 0.1 s between the two timeouts and miss such a bug there; the Linux jobs catch it.
- Process suite on 7.4 (`sf-php84`): 1 failure, `testWaitStoppedDeadProcess`, the same on unmodified 7.4.
- Applies cleanly to 8.1 and 8.2.
- Independent reviewer (2026-12-24): GREEN. Its own 0.6 s and 0.95 s stalls in `wait()` fail 9/9 before and pass 9/9 after; its own mutations fail the fixed test.
- Not checked: a Windows run.

## Links
- Pattern row (`targets/symfony/PATTERNS.md`): `A general timeout is expected.`
- PR text: `pr-body.md` (`XXX`: the review page, on the board).
- Same family: fix-42 (`repro/process-iterator-tests-bounds`), fix-54 (`repro/process-onempty-timeout`).
