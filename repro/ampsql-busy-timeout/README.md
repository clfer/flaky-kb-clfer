# fix-68: AmpSqlTransportTest::testAWorkerStoppingMidBatchLeavesTheRestAvailable, testSetupIsIdempotent

- Board record: `fix-68` · cause: `messenger-ampsql-1s-busy-timeout` · repository: `symfony/symfony` · base branch: `8.2`
- CI failures: `Could not start the SQLite child process: Unable to prepare statement: database is locked`.
  `testAWorker…` (8.3 only): jobs 159630957913 (12-24), 162030302273 (12-28), 162306017119 and 162677026766 (12-29), all
  Windows x86, and 162319008291 (12-29, Linux, PHP 8.6). `testSetupIsIdempotent`: job 161338300930 (12-27, Linux, PHP 8.5),
  and before it 8 jobs whose logs were still readable: Linux 120841444299 (10-24), 141431202488 (11-29, push on 8.2),
  151910798120 (12-14, push on 8.3); Windows 114875845624 (10-12), 117689924972 (10-18), 126218522718 (11-03),
  134055597950 (11-17), 134701655450 (11-18). fix-02 (symfony/symfony#68320,
  merged 11-23) put the earlier ones down to the pool's close; the jobs of 12-14 and 12-27 had its follow-up
  (symfony/symfony#68322) and failed all the same.

## Intent
`testAWorker…` (85f9e27fafd): the messages a stopped worker fetched but did not handle are available to another consumer
at once, not after the redeliver timeout. `testSetupIsIdempotent`: two transports can set up the same database at the
same time, and again, and it works afterwards.

## Mechanism
`createTransport()` gives every connection a busy timeout of 1 s. When a second transport starts its SQLite child process,
`WorkerProcess::enableWal()` (fabpot/amphp-sqlite3 v1.1.0) retries `PRAGMA journal_mode = wal` for that time only, then the
start fails. Two moments hold an exclusive lock on the file while they wait for the disk:

- `testAWorker…`: `Worker::run()` ends with `closeReceivers()`, so the first transport closes its connection, the last one
  on the file: SQLite takes the exclusive lock, copies the WAL into the database and flushes both. The test opens the second
  transport right then. The other tests of the class with two transports keep the first one open, and never failed this way.
- `testSetupIsIdempotent`: one transport switches the new file to WAL while the other one opens it.

Likely, not proven: no CI log shows how long the lock was held. SQLite writes of up to 3.5 s were measured on the
Windows runners for `repro/lock-expiring-ttl` (fix-63).

The second error of job 161338300930, `testConcurrentConsumersClaimMessageOnlyOnce`, likely follows from the first one. It
names no cause, and fails in the first connection to its own new file. Run together on 8.3 at 700 ms without the fix,
`testSetupIsIdempotent` failed 6 times out of 6 and this test, right after it, 4 times out of 6 with the same trace; it
passes alone, and both pass 4 times out of 4 with the fix. How the first failure reaches the second test was not looked
into. The older failures of this test (up to 11-03) are not explained by this.

## Deterministic repro
`../lock-expiring-ttl/slow-fsync.c`, an `LD_PRELOAD` shim that makes every `fsync()`/`fdatasync()` take `STALL_MS` longer
(the child processes inherit it):

    gcc -shared -fPIC -o slow-fsync.so slow-fsync.c -ldl    # in the sf-php84 container
    LD_PRELOAD=…/slow-fsync.so STALL_MS=700 php phpunit \
        src/Symfony/Component/Messenger/Bridge/AmpSql/Tests/Transport/AmpSqlTransportTest.php --filter <method>

| test | branch | before | after |
|---|---|---|---|
| `testAWorker…` | 8.3 | 0 and 200 ms pass; 400, 700, 1500 ms fail with the CI message | 0, 700, 1500, 4000 ms pass |
| `testSetupIsIdempotent` | 8.2 | 0 ms passes; 400 and 700 ms fail with the CI message | 0, 700, 1500, 4000 ms pass |
| `testReleaseMakesTheMessagesAvailableAgain` (control: two transports, none closed) | 8.3 | 700 and 1500 ms pass | |

One run each, unless said otherwise. `AmpSqlEventLoopIntegrationTest` has the same 1 s, but passes at 700 and 1500 ms: left as it is.

## Fix and verification
Test-only: the busy timeout of `createTransport()` is 30 s, like its `childConnectTimeout`. It only bounds a wait; no test
of the class checks it, and no assertion changes. Mutants, each caught by the fixed test: `release()` keeps
`delivered_at` (8.3, `testAWorker…`); `CREATE TABLE` without `IF NOT EXISTS` (8.2, `testSetupIsIdempotent`). Messenger suite
on 8.2: 3107 tests OK; AmpSql bridge on 8.3 with the same change: 97 tests OK. Not run on Windows.
Reviewer: GREEN, same repro, mutants and suites.

`testSetupIsIdempotent` keeps its `transient-on-windows` group (fix-02): another failure seen in this class,
`Starting the process failed`, is not explained by this.
