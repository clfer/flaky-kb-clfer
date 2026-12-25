# pd-03: SADDEX_Test::testAddsMembersWithExpiration

- Board record: `pd-03` · cause: `saddex-relay-expired-members` · entry ids: `Predis\Command\Redis\SADDEX_Test::testAddsMembersWithExpiration@with PX modifier#263da791`, `Predis\Command\Redis\SADDEX_Test::testAddsMembersWithExpiration@with combined modifiers#263da791` · repository: `predis/predis` · base branch: `main`
- CI failures: 7 in 6 runs on 6 branches, 2026-11-17..12-18, always the Relay suite of the job PHP 8.0 (Redis 8.12); run and job ids: `flaky-scan/predis/causes.json`. Message: `Failed asserting that two arrays are identical.` at the last assertion, `member2`, `member1` for an empty array.

## Intent
SADDEX must add all the members and send the expiry (EX, PX, EXAT, PXAT, with or without a condition) so that the server really expires them: readable right after the call, gone once the time has passed. Read in the test body, its data provider and predis/predis#1749, which added it.

## Mechanism
The test calls SMEMBERS before it waits, so Relay keeps the members in its in-memory cache (`src/Connection/RelayFactory.php`, `OPT_USE_CACHE`, on by default). When members expire, Redis hides them from its own replies at once, but tells Relay to drop its copy only when the periodic expiry cycle deletes them. With `hz` 10 this cycle runs every 100 ms, and the "PX" and "combined" cases leave exactly 100 ms (PX 100, wait 200 ms).

- Seen on PHP 8.0 only, but not tied to it: the CI has no Relay build for PHP 7.2, and had none for 8.6 on 2026-12-11 ("Could not install relay-nightly"). On 2026-12-18 it had one: 8.6 ran the same test under Relay in the two failing runs of that day and passed.
- SADDEX only: HPEXPIRE, SPEXPIRE, HSETEX, HGETEX... wait 200 ms too, but do not read the key first, so nothing is cached.

Time after SADDEX PX 100 at which SMEMBERS is empty (`latency.php`):

| | min | median | max | stale at 200 ms |
|---|---|---|---|---|
| Relay cache, `hz` 10 (default) | 102 | 150 | 204 | 1 of 100 |
| Relay cache, `hz` 100 | 100 | 107 | 112 | 0 of 100 |
| Relay cache, `hz` 1 | 468 | 936 | 994 | 40 of 40 |
| Relay cache, active expiry off | never (1500 ms polled) | | | 15 of 15 |
| Relay without its cache, `hz` 10 | 99 | 101 | 105 | 0 of 100 |
| Relay without its cache, active expiry off | 100 | 102 | 103 | 0 of 15 |
| no Relay, `hz` 10 | 97 | 101 | 107 | 0 of 100 |

## Deterministic repro
No patch: the server is told not to delete expired data (`DEBUG SET-ACTIVE-EXPIRE 0`). From the predis worktree:

    docker build -t predis-relay80 - < <kb>/repro/saddex-relay-expired-members/relay80.Dockerfile
    <kb>/repro/saddex-relay-expired-members/with-redis.sh a 10 0 php vendor/bin/phpunit -c phpunit.relay.xml tests/Predis/Command/Redis/SADDEX_Test.php --filter testAddsMembersWithExpiration

Expected: before the fix, 5/5 data sets fail with the CI message; after it, all pass. With `1 1` in place of `10 0` (`hz` 1), "EX", "PX" and "combined" fail before the fix. Install the dependencies with PHP 8.0.

## Fix and verification
The test gets its client with the Relay cache disabled (`createClient(['cache' => false])`), so both reads come from the server. No assertion removed or weakened, no time added. No longer covered by this test: that Relay's own cache drops expired members, which is Relay's behaviour, not SADDEX's.
- Repro: active expiry off, 5/5 fail before, 25/25 pass after; `hz` 1, 3/5 fail before, 25/25 pass after.
- Natural rate, "PX" and "combined": 10 of 960 before, 0 of 960 after.
- Mutations in `src/Command/Redis/SADDEX.php`, each fails the fixed test with and without Relay: expiry dropped, PX sent as EX and PXAT as EXAT, last member dropped.
- Whole default and Relay suites on Redis 8.12.0 and PHP 8.0: the same failures on the base and on the fix. Default 7 and Relay 3: SSL and pub/sub tests that need a setup not run locally. The 3 others under Relay (`ACL_Test` module privileges, `CLIENT_Test::testSetInfoToCurrentClientConnection`) come from the Relay nightly built on 2026-12-25 at 10:07 UTC: they also fail in the CI of the pull request, on PHP 8.0 and 8.6 with Redis 8.2 and 8.12, and passed in the last run before that build (51726760270). php-cs-fixer and PHPStan clean on the file.

- Independent review: GREEN on 2692770a (2026-12-25), with its own run of the repro, the mutations and the suites.

## Left as it is
The first read must happen within 100 ms of SADDEX: a stall that long would fail it. Not seen in CI.

## Links
- Pattern row: `targets/predis/PATTERNS.md`
- PR: [predis/predis#1830](https://github.com/predis/predis/pull/1830)
