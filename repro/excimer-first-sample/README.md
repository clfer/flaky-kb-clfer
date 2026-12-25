# sen-01: ContinuousProfilerTest::testStopDiscardsProfileChunkWithOnlyIdleSamples

- Board record: `sen-01` · entry id: `Sentry\Tests\Profiling\ContinuousProfilerTest::testStopDiscardsProfileChunkWithOnlyIdleSamples#263da791` · repository: `getsentry/sentry-php` · base branch: `master`
- CI failures: 9 runs, 2026-11-23..12-24 (cause `excimer-random-first-sample`; the extra report is in all 9 logs), last [51552388484](https://github.com/getsentry/sentry-php/actions/runs/51552388484): `Failed asserting that two arrays are identical`, `'profile_chunk' => ['insufficient_data' => 1]` for `[]`, at `assertClientReports([])`

## Intent
When no code was sampled and the chunk holds only the idle sample that `pause()` adds, `stop()` must send no profile chunk and record no `insufficient_data` client report: no profiling data was lost. Read in the test body and its comment, #2310 which added it, and `ContinuousProfiler::completeChunk()`.

## Mechanism
`ContinuousProfiler::start()` starts an Excimer timer with a period of 10.1 ms, whose first sample comes after a random part of that period (`initial` in `excimer.c`). When it falls between `start()` and the `stop()` of the timer in `pause()`, the chunk has one real sample: fewer than `ProfileChunk::MIN_SAMPLE_COUNT`, so `completeChunk()` rightly records `insufficient_data`. A test bug. Natural rate on a laptop: 6 failures in 20000 repeats, with the CI message.

## Deterministic repro
`stall-after-start.patch` stalls `start()` for one period once the timer runs, so exactly one sample is taken. Image: `Dockerfile` here (`sf-php84` plus Excimer).

    git apply <kb>/repro/excimer-first-sample/stall-after-start.patch
    php vendor/bin/phpunit tests/Profiling/ContinuousProfilerTest.php --filter OnlyIdleSamples

Expected: before the fix, N/N fail with the CI message (5/5 here); after it, N/N pass (300/300). With 20 ms instead of 10.1 ms, 2 samples are taken and the old test fails one assertion earlier (a chunk is sent); the fixed test passes 300/300.

## Fix and verification
Test only. The profiler starts before a client is bound, with 1 sample per chunk: a sample taken before the pause goes to the flush callback at once and is discarded (session not decided yet). The client is then bound and `stop()` completes a chunk that holds only the idle sample (checked by printing the entries under the injected stall: `real` with the session undecided, then `idle` with it sampled).
- Assertions removed, weakened or moved: none; `isPaused()` after the binding is added.
- No longer covered by this test: a client already bound at `start()`. `stop()` takes the same path in both cases.
- Mutations of `completeChunk()`, each fails the fixed test: idle-only chunk no longer returned early; idle samples counted as real ones; idle-only chunk sent.
- Natural rate after the fix: 0 failures in 60000 repeats. Whole suite green (2238 tests, 26 skipped, the same as on the base); php-cs-fixer, PHPStan and Mago clean.

## Links
- Pattern row: `targets/sentry-php/PATTERNS.md`
- PR: not opened yet
- Review: GREEN on 20b9d55 (2026-12-25); own repro, a 10.2 ms stall in `pause()`, 5/5 fail on the base, 5/5 pass on the fix; 20000 plain repeats: 14 failures on the base, 0 on the fix
