# sen-02: GuzzleTracingMiddlewareTest::testTrace

- Board record: `sen-02` · entry id: `Sentry\Tests\Tracing\GuzzleTracingMiddlewareTest::testTrace@1#24dcfe4b` · repository: `getsentry/sentry-php` · base branch: `master`
- CI failure: run 42047061641, job 127312784242 (2026-11-05, master, Windows, PHP 7.2): `Expectation failed for method name is "captureEvent" when invoked 1 time(s). Method was expected to be called 1 times, actually called 0 times.`

## Intent
`testTrace`: a request made inside a sampled transaction gives one `http.client` span and one breadcrumb, sent with that transaction (test body). The behaviour the fix guards: `sample_rand` is in [0, 1), as the code comments and the check of the incoming header say, so a transaction at sample rate 1 is always sampled.

## Mechanism
A product bug. `TransactionMetadata`, `PropagationContext` and `TraceHeaderParserTrait` do `round(Random::float(), 6)`. The highest float is 0.9999999995; from 0.9999995 up the result is 1.0. `TransactionSampler` then compares `$sampleRand < $sampleRate`: false at rate 1. That is 1 draw in 2 million. The CI log holds no trace of the drawn value: that this failure is this bug stays likely, not proven.

## Deterministic repro
`highest-draw.php` replaces `random_int()` in `Sentry\Util` by one that returns its highest value. Copy it into the worktree as `.inject.php`, then:

    WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --bootstrap .inject.php --filter 'GuzzleTracingMiddlewareTest::testTrace with' tests/Tracing/GuzzleTracingMiddlewareTest.php

Expected: before the fix, the data sets fail with the CI message; after it, 4/4 pass. The injection does not apply to the code of 2026-11-05, which called `mt_rand()`; the arithmetic is the same.

## Fix and verification
`Random::sampleRand($min, $max)` cuts off the decimals after the 6th, and never returns less than `$min` (0.0157 would become 0.015699). New test `tests/phpt/sample_rand_stays_in_range.phpt`: it fails on master (`float(1)`, a transaction at rate 1 not sampled) and passes with the fix.
- Mutations: rounding again, or no lower limit: the new test fails for each.
- No existing test changed. Unit suite: 2207 tests pass, 71 skipped. PHPStan, Mago, php-cs-fixer clean. The changed files parse on PHP 7.2, where the helper gives the same values.
- Independent review: GREEN on 7db962f; it saw the repro fail 4/4 before and pass 4/4 after, and 4 mutations caught.
- 6 million random draws over random ranges: none out of range.

## Links
- Pattern row: `targets/sentry-php/PATTERNS.md`
