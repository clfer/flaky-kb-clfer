# pd-01: FTHYBRID_Test::testHybridSearchQueryWithCombineScoreAliases

- Board record: `pd-01` · entry ids: `Predis\Command\Redis\Search\FTHYBRID_Test::testHybridSearchQueryWithCombineScoreAliases#5d26f188` and `#68613f57` · repository: `predis/predis` · base branch: `main`
- CI failures: 12 runs, 2026-11-12..12-18, Redis 8.12 (the only CI version that runs FT.HYBRID), e.g. [50332871166](https://github.com/predis/predis/actions/runs/50332871166/job/155264885054): `Failed asserting that an array does not have the key 'vsim_score'.` (`FTHYBRID_Test.php:498`)

## Intent
Each score alias set with `as()` must reach the reply on the right documents: `vsim_score` only on those found by the vector search, `search_score` only on those matching the text query, `combine_score` (in place of `__score`) on all. Read in the test body and in the commit that added it (f11e8550, #1607).

## Mechanism
The test queries with the ASCII string `abcd1234efgh5678`. Read as FLOAT32 it is (1.7e22, 1.7e-7, 4.4e24, 4.4e-5), so every squared L2 distance to the items is about 1.9e49, above the FLOAT32 maximum of 3.4e38: infinity. All vector scores are 0 (seen in the replies) and the "3 nearest" are an arbitrary choice among five equal documents. The test expects item:0, item:1 and item:2.

The triage blamed `ef(1)` with `k(3)`. Refuted: with this vector, over all 120 insertion orders (5 rounds), item:0-2 come back in 61/600 with `ef(1)`, 60/600 with `ef(10)`, 60/600 on the FLAT field. With `[1, 2, 7, 8]`: 600/600 for all three.

Natural rate, Redis 8.12.0, items written in the usual order: another trio in 29 of 500 fresh indexes with `ef(1)`. Why the order of the tie varies between identical runs was not traced in the server (likely the random level HNSW gives each node). The CI logs do not print the scores, so the tie itself is seen locally only.

## Deterministic repro
`reverse-insertion.patch` writes the items in reverse order, same keys and values:

    git apply <kb>/repro/fthybrid-query-vector/reverse-insertion.patch
    DOCKER_OPTS="-e REDIS_STACK_SERVER_PORT=6379" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --group realm-stack --filter ScoreAliases tests/Predis/Command/Redis/Search/FTHYBRID_Test.php

Expected: before the fix, N/N fail with the CI message (and `testHybridSearchQueryWithVsimScoreAliases` with `has the key`); after it, N/N pass. Redis container: `targets/predis/CHECKLIST.md`.

## Fix and verification
Both tests query with `VectorUtility::toBlob([1, 2, 7, 8])`: squared distances 0, 4, 10, 12, 32, so item:0-2 are the nearest. No assertion changes, `ef(1)` stays.
- Repro: 3/3 fail before, 3/3 pass after, then 500 repeats with the injection pass.
- Without injection, 1000 repeats of both tests: 62 failures before (43 and 19), 0 after.
- Mutations: dropping the alias of the vector search, of the text search or of the combination in `src/` each fails the fixed test.
- `--group realm-stack`: 1381 tests green; disconnected tests green; php-cs-fixer and PHPStan clean. Relay runs: not run locally.
- Independent review: GREEN on 85a62d81 (2026-12-23); its own repro failed 20/20 on the base and passed 200/200 on the fix.

## Left as it is
- Four other tests keep the same ASCII vector: their assertions hold whichever neighbours come back.
- `testHybridSearchQueryWithLoadApplyAndParams` uses another ASCII vector (`abcd1234abcd5678`) and expects exact results. It, and other tests of the class with exact results, rely on ties being returned in insertion order by the FLAT field or the text search. Under the injection above, 7 tests outside `ScoreAliases` fail for that reason, so run it with `--filter ScoreAliases` only. In the normal order this is stable: 60 repeats of the whole class pass and no such failure is part of this cause's CI evidence.

## Links
- Pattern row: `targets/predis/PATTERNS.md`
- PR: not opened yet
