# Flaky-test patterns: predis/predis

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Failed asserting that an array does not have the key 'vsim_score'` (or `has the key`) in predis `FTHYBRID_Test` `…ScoreAliases` tests, Redis 8.12, 2026-11..12 | the query vector is an ASCII string: as FLOAT32 its values reach 4.4e24, every squared L2 distance overflows to infinity, all documents tie and the nearest neighbours are arbitrary. Not the approximate search: a larger `ef` or a FLAT field ties as well (pd-01, `repro/fthybrid-query-vector/README.md`) | a real query vector (`VectorUtility::toBlob([1, 2, 7, 8])`) with distinct distances to the data |
| `Failed asserting that two arrays are identical.` with `0` for `1` at an `LT` or `GT` call of an `…EXPIREAT_Test`, 2026-10..12 | the test reads `time()` again for each command: when the second changes between two calls, the two expiries become equal and Redis refuses the second (pd-02, `repro/expiry-second-boundary/README.md`) | read the clock once per test, keep the expiries several seconds apart |
| `Failed asserting that -2 is identical to <timestamp>` (`PEXPIRETIME_Test`), or `2` for `1` from `HPEXPIREAT` | an expiry of `time() + 1` can be a few ms away: already past when the server gets it (pd-02, same notes) | an expiry far enough ahead when the test does not wait for it; else start from the current millisecond, or 2 s ahead in whole seconds and a longer wait |
| `Failed asserting that two arrays are identical.` with the expired members or fields for an empty array, in the Relay suite only (`SADDEX_Test`, PHP 8.0, 2026-11..12) | the test reads the key before it waits, so Relay caches it; Redis tells Relay to drop expired members only when its expiry cycle deletes them, up to 100 ms later (`hz` 10) (pd-03, `repro/saddex-relay-expired-members/README.md`) | read with the Relay cache disabled: `$this->createClient(['cache' => false])` |
| `NOPERM User testUser has no permissions to run the 'client\|tracking' command` or `Unknown error (RELAY_ERR_OTHER` in predis `ACL_Test`, Relay suite, since the Relay nightly of 2026-12-25 | Relay sends CLIENT TRACKING and INFO itself for each new user, and the nightly reports their refusal at AUTH (pd-04, `repro/relay-064-client-tracking/README.md`) | upstream's (predis/predis#1832): group `relay-incompatible`, an admin client grants the rules and the refusal must name the command. Keeping the test under Relay: grant the test user `+info` and `+client\|tracking` (checked, not merged) |
