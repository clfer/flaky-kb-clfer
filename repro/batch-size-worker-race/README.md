# pt-01: WrapperRunnerTest::testWrapperRunnerHandlesBatchSize

- Board record: `pt-01` · cause: `batch-size-worker-race` (38 entries, one failure and its consequences) · repository: `paratestphp/paratest` · base branch: `7.x`
- CI failures: 16 jobs of 14 runs, 2026-10-13..12-22 (list: `flaky-scan/paratest/causes.json`): `Failed asserting that actual size 3 matches expected size 2.`, data set "Two processes with batchsize = 2 should have 2 pids and 2 tokens"

## Intent
`--max-batch-size` restarts a worker exactly when that worker has run its own batch: with one process, one pid per batch; with two processes and a batch size of 2, four classes need no restart, so 2 pids and 2 tokens. The two-process case is the only one that shows that the count is kept per worker, not for the whole run. Read in the data provider, #714 which added it, and `WrapperRunner::assignAllPendingTests()`.

## Mechanism
`assignAllPendingTests()` gives the first two classes one to each worker, then each next class to whichever worker is free. When one worker runs two classes before the other has finished its first, it has filled its batch with a class still pending: `destroyWorker()` and `startWorker()` give a third pid. That is the documented behaviour of the runner; the test assumed an even split. No CI log shows which worker was slow, but nothing else gives a third pid. None in the scanned window before #1149 (polling every 1 ms instead of 10 ms); likely because a class then took several 10 ms cycles, longer than the usual gap between two process starts.

## Deterministic repro
`late-worker.patch` starts worker 2 half a second late. Image: `Dockerfile` here (`sf-php84` plus `pcntl` and `pcov`).

    git apply <kb>/repro/batch-size-worker-race/late-worker.patch
    php vendor/bin/phpunit --no-coverage --no-logging --filter 'Two processes with batchsize = 2'

Expected: before the fix, N/N fail with the CI message (5/5 here); after it, N/N pass (10/10, and 10/10 with worker 1 late).

With nothing injected, before and after the fix: 2 of 30 and 0 of 160 fail on a laptop with other runs alongside; 12 of 20 and 0 of 20 with `DOCKER_OPTS=--cpus=0.4`.

## Fix and verification
Test only. In its nth class, each worker of the fixture waits until n classes per process have started (30 s at most). The last two classes therefore run at the same time, so on two workers: the split is 2 and 2 whatever their speed. The number of processes reaches the fixture through a file beside its pid and token files. With one process there is nothing to wait for.
- Assertions removed, weakened or moved: none. `WrapperRunner` is not changed.
- Mutations of `WrapperRunner`, each fails the fixed test: batches counted for the whole run instead of per worker (4 pids for 2, two-process data set); batch size ignored (one-process data sets with batch sizes 1 and 2).
- When the time limit is reached, the class fails in the nested run and the workers go on; the test then judges the pids as before.
- Suite green: 304 tests, 2 skipped, the same as on the base; phpcs and PHPStan clean. PHP 8.4 only.

## Links
- Pattern row: `targets/paratest/PATTERNS.md`
- PR: not opened yet
- Review: GREEN on 0b72aae (2026-12-26); own runs with worker 1 or 2 late, 5/5 fail each on the base, 5/5 pass each on the fix; 5 mutations of `WrapperRunner`, each fails the fixed test
