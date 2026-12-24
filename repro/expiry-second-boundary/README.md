# pd-02: HPEXPIREAT_Test, HEXPIREAT_Test and PEXPIRETIME_Test, expiries from time()

- Board record: `pd-02` · cause: `expiry-second-boundary` · entry ids: `Predis\Command\Redis\HPEXPIREAT_Test::testHashExpiresCorrectlyWithFlags#263da791`, `Predis\Command\Redis\HEXPIREAT_Test::testHashExpiresCorrectlyWithFlags#263da791`, `Predis\Command\Redis\HPEXPIREAT_Test::testHashExpiresCorrectlyWithNoFlags@with all fields expired#263da791`, `Predis\Command\Redis\PEXPIRETIME_Test::testReturnsCorrectExpirationTimeForGivenKey#4af63f9c` · repository: `predis/predis` · base branch: `main`
- CI failures: 8 runs on 7 branches, 2026-10-01..12-18; run and job ids: `flaky-scan/predis/causes.json`

## Intent
HEXPIREAT and HPEXPIREAT must send the timestamp, fields and flag so that the server sets or refuses the expiry as NX, XX, GT and LT say, answers -2 for a missing key or field, and really expires only the named fields. PEXPIRETIME must return the exact millisecond timestamp set, -1 without expiry and -2 for a missing key, in RESP2 and RESP3. Read in the test bodies and the commits that added them (8fbd34c6, 64604de7, 4195f137).

## Mechanism
Two effects of `time()` being the start of the current second:
- **Two reads of the clock.** The flag tests call `time() + n` for each command. When the second changes between the GT call (+3) and the LT call (+2), both give the same expiry, LT needs a smaller one, and Redis answers 0. CI log: always line 109, `0` instead of `1`.
- **`time() + 1` can be a few ms away.** The expiry is already past when the server gets it: HPEXPIREAT answers 2 (field deleted; CI log, line 89), PEXPIRETIME answers -2 (CI log, line 73).

## Deterministic repro
`stall-across-second.patch` waits, on the HSET or SET that starts each test, until 50 ms before the next second, then stalls the expiry command number `PD02_STALL_AT` by 80 ms:

    git apply <kb>/repro/expiry-second-boundary/stall-across-second.patch
    DOCKER_OPTS="-e PD02_STALL_AT=5" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --filter WithFlags tests/Predis/Command/Redis/HPEXPIREAT_Test.php
    DOCKER_OPTS="-e PD02_STALL_AT=5" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --filter WithFlags tests/Predis/Command/Redis/HEXPIREAT_Test.php
    DOCKER_OPTS="-e PD02_STALL_AT=1" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --filter NoFlags tests/Predis/Command/Redis/HPEXPIREAT_Test.php
    DOCKER_OPTS="-e PD02_STALL_AT=1" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --filter NoFlags tests/Predis/Command/Redis/HEXPIREAT_Test.php
    DOCKER_OPTS="-e PD02_STALL_AT=1" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --filter ExpirationTime tests/Predis/Command/Redis/PEXPIRETIME_Test.php

Expected: before the fix, each command fails with the CI message; after it, all pass. Redis container: `targets/predis/CHECKLIST.md`.

## Fix and verification
Flag tests: one read of the clock, expiries 10 s apart (+10, +20, +30 for +1, +2, +3). PEXPIRETIME: 10 s ahead. HPEXPIREAT without flags: 1 s from the current millisecond. HEXPIREAT without flags, whole seconds only: +2 s and a wait of 3 s instead of 2 (3 s more for the class). No assertion removed or weakened. Fixed as well, same flaw but not seen in CI: PEXPIRETIME Resp3, HEXPIREAT without flags.
- Repro: every command above fails before (once each), passes 3/3 after; the flag tests also with `PD02_STALL_AT=6`.
- Natural rate, 5000 repeats per test: 3 (HPEXPIREAT flags), 2 (HEXPIREAT flags) and 6 of 10000 (both PEXPIRETIME tests) before; 0 after.
- Mutations in `src/`, each fails the fixed tests: flag dropped, GT and LT swapped, extra field sent, PEXPIRETIME sent as EXPIRETIME, (H)PEXPIREAT sent as (H)PEXPIRE.
- Default suite on Redis 8.12.0: green but for 11 SSL, timeout and pub/sub tests that need servers not run locally; the same 11 fail on the base. php-cs-fixer and PHPStan clean on the three files. Relay runs and the `realm-stack` group: not run.
- Independent review: GREEN on a1ae9ba3 (2026-12-24); its own repro failed 8 of the 10 connected tests on the base and none on the fix.

## Left as it is
`SEXPIREAT_Test` (KeyDB), `HGETEX_Test` and `HSETEX_Test` also use `time() + 1`; no failure of theirs is in this cause and they were not analysed.

## Links
- Pattern rows: `targets/predis/PATTERNS.md`
- PR: not opened yet
