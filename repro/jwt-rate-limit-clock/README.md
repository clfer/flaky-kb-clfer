# gcp-01: CachedKeySetTest::testRateLimitWithExpiresAfter

- Board record: `gcp-01` · entry id: `Firebase\JWT\CachedKeySetTest::testRateLimitWithExpiresAfter#abd9b4a9` · repository: `googleapis/google-cloud-php` · base branch: `main`
- CI failures: 8 jobs, 2026-09-21..12-18, `Some predictions failed: … Expected exactly 15 calls … but N were made`

| Job | Date | Calls made |
|---|---|---|
| 106402630362, 106405229573 | 09-21 | log not read (GitHub: Server Error) |
| 107851512369 | 09-24 | 17 |
| 111894117162 | 10-05 | 17 |
| 114937841808 | 10-12 | 17 |
| 141415473908 (Windows) | 11-29 | 12 |
| 145366728289 | 12-04 | 13 |
| 154944033523 | 12-18 | 11 |

## Intent
Once the rate limit is reached, calls to the JWKS endpoint resume when the rate-limit window ends: the expiry stored
with the counter must survive each save of the counter, neither lost nor pushed back. Read in the test body and in
php-jwt #543 (the bug), #550 and #556 (the fixes).

## Mechanism
`isHit()` of the test's cache item compares `getTimestamp()` values, i.e. whole seconds. An entry stored at 12:00:00.950
to expire in 1 second expires at 12:00:01.000, 50 ms later. When the second changes after k of the first 12 calls,
`CachedKeySet::rateLimitExceeded()` opens a new 60 s window early and the total is `min(k, 10) + min(10, 17 - k)` instead
of 15. Measured for k = 0 to 12: 10, 11, 12, 13, 14, 15, 16, 17, 17, 17, 17, 16, 15. k = 5 passes by coincidence, k = 12 is
the normal case. All six counts read in CI fit. The entry never
expires too late: `sleep(1)` always crosses a second.

## Deterministic repro
`inject.patch` starts the rate-limited part 0.9 s into a second and pauses 150 ms after `PAUSE_AFTER` requests (0 to
12). It applies before and after the fix. From the clone's root:

    git apply <kb>/repro/jwt-rate-limit-clock/inject.patch
    cd Jwt && DOCKER_OPTS="-e PAUSE_AFTER=1" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --filter 'testRateLimitWithExpiresAfter$'

Before the fix: 11 of the 13 values fail with the counts above, 5 and 12 pass. After it: all 13 pass.

## Fix and verification
Branch `fix-jwt-rate-limit-clock` of `clfer/google-cloud-php-fork`, also `fix.patch` (on 0ff7c68a81): the in-memory cache can take a `\DateTime` as its clock; the test moves it by one second
instead of `sleep(1)`. No assertion removed or weakened. The entry still expires after 1 second of the cache's time.
- Mutations of `CachedKeySet::rateLimitExceeded()`, each fails the fixed test: expiry not set on save (10 calls), expiry
  pushed back on each save (10), stored expiry ignored (10), limit never applied (17).
- `Jwt` suite: 137 tests, OK. PHPCS and PHP CS Fixer clean.
- Known gap, the same before and after: `expiresAfter(1)` on each save is not caught (the test's own window is 1 s).
- Independent review: GREEN on 3b33eef04.

## Links
- Pattern row: `targets/google-cloud-php/PATTERNS.md`
- PR: none yet
