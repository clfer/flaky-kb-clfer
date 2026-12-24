# fix-63: ExpiringStoreTestTrait::testExpiration, testRefreshLock (PdoStoreTest, DoctrineDbalStoreTest)

- Board record: `fix-63` · cause: `lock-expiring-trait-2s-ttl-stall` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures: `LockExpiredException: Failed to store the "…ExpiringStoreTestTrait::testRefreshLock" lock.`, e.g. jobs
  158497460493 (Windows, 8.2, 2026-12-23), 151909458581 (Windows, 8.1, 12-14), 140533461058 (Linux, 8.2, 11-27).

## Intent
A store must drop a lock by itself when its TTL ends: after `putOffExpiration()` with a short TTL the lock exists, and
once the TTL has passed `exists()` returns false without any delete (trait of 018e0fc3301; both test bodies are the same
since 8cff565947e, 2018).

## Mechanism
`putOffExpiration()` starts the key's 2 s lifetime (`Key::reduceLifetime()`), runs the UPDATE, then `checkNotExpired()`
(`ExpiringStoreTrait.php:27`) reads the clock again. On a SQLite file the UPDATE creates a rollback journal, flushes it
and the database to the disk, then deletes the journal. On a loaded runner that alone can pass 2 s.

Measured with `lock-probe.php` on 6 `windows-2022` runners beside the whole "all extensions" suite (clfer/symfony-fork,
branch `ci-repro-fix63`, run 51630855942), 5664 `PdoStore::putOffExpiration()` calls per setting:

| database | slowest call | calls over 500 ms |
|---|---|---|
| file, SQLite defaults (the tests) | 3520 ms | 14 |
| file, `synchronous = OFF` | 997 ms | 2 |
| file, `synchronous = OFF`, `journal_mode = MEMORY` | 23 ms | 0 |
| `:memory:` | about 1 ms | 0 |

The in-memory column rules out CPU starvation as the source. The test itself did not fail in those 6 suite runs, and no
CI log shows the duration of the failing UPDATE. The two Linux failures have the same trace; Linux was not measured.

## Deterministic repro
`slow-fsync.c` is an `LD_PRELOAD` shim that makes every `fsync()`/`fdatasync()` take `STALL_MS` longer.

    gcc -shared -fPIC -o slow-fsync.so slow-fsync.c -ldl    # in the sf-php84 container
    LD_PRELOAD=…/slow-fsync.so STALL_MS=700 php phpunit src/Symfony/Component/Lock/Tests/Store/PdoStoreTest.php \
        --filter '/::(testExpiration|testRefreshLock)$/'

Expected: before the fix, 0 and 300 ms pass, 700 ms fails every test with the CI message (several flushes per commit);
after it, 700 and 3000 ms pass. Same for `DoctrineDbalStoreTest`.

## Fix and verification
Test-only: `getStore()` of both classes sets `PRAGMA synchronous = OFF; PRAGMA journal_mode = MEMORY`. No TTL, sleep or
assertion changes, and the other stores that use the trait are not touched. `PdoStoreTest::getStore()` now passes a PDO
instance instead of a DSN; `testDsnWithSQLite` still covers the DSN.

Mutation check, 3 mutants per store, each fails both tests: the refresh writes the initial TTL to the row, `exists()`
ignores the expiration, the refresh writes an expired row. Lock suite: 538 tests, OK (266 skipped, no servers).

Sibling: `DoctrineDbalStoreTest::testPutOffExpirationKeepsTheFractionalPartOfTheTtl` (cause
`lock-dbal-fractional-ttl-windows-stall`) opens its own connection, so this fix does not cover it. It fails the same way
under the shim.
