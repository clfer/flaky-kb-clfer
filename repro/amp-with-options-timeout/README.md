# fix-61: AmpHttpClientTest::testWithOptionsKeepsTheQueryOfPreviousCalls

- Board record: `fix-61` · entry id: `Symfony\Component\HttpClient\Tests\AmpHttpClientTest::testWithOptionsKeepsTheQueryOfPreviousCalls#854d9dfa` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures, Windows `x86 / minimal-exts / lowest-php` only, always `TimeoutException: Idle timeout reached for "http://localhost:8057/?b=c&a=a".`: 7.4 pushes [153271051976](https://github.com/symfony/symfony/actions/runs/49753672818/job/153271051976) (2026-12-16), [158273753245](https://github.com/symfony/symfony/actions/runs/51239971376/job/158273753245) and [158937288881](https://github.com/symfony/symfony/actions/runs/51434968783/job/158937288881) (2026-12-23), PR run [156207543243](https://github.com/symfony/symfony/actions/runs/50623934738/job/156207543243) (2026-12-20).

## Intent
A later `withOptions()` call, even one without a `query` option, must keep the default query of the previous calls. Added with the product fix ead59f44e47 (2026-12-09). The `timeout` is only an option that is not `query`; its value checks nothing.

## Mechanism
The test asks for `/`, which answers at once, but overrides the 30 s timeout of `AmpHttpClientTest::getHttpClient()` with 5 s. On the loaded Windows runner the answer can take longer.
- Holds: d879aced435 (2026-01-28, "Fix Windows job") raised that client's timeout from 5 to 30 s; this test brings the 5 s back.
- Holds: fix-38 measured Amp windows over 5 s on the fork's Windows runners with PHP 8.2.0, nothing injected (`repro/pause-replace-stall`).
- Weak: what stalls in these four jobs (test process or test server). Their logs don't show it.
- Refuted for 7.4: the PowerShell DNS lookup of amphp/dns 2 (symfony/symfony#66612, 8.1+). The 7.4 job installs amphp/dns 1.x.

## Deterministic repro
`stall-query-74.patch` delays the answer to this request by 5.5 s:

    git apply <kb>/repro/amp-with-options-timeout/stall-query-74.patch
    ./phpunit src/Symfony/Component/HttpClient/Tests/AmpHttpClientTest.php --filter testWithOptionsKeepsTheQueryOfPreviousCalls

Before the fix it fails, after it passes: Amp 5, Curl and Native on PHP 8.4; Amp 4 on PHP 8.2 (the versions of the CI job). Amp and Curl give the CI message, Native its own read error (`HTTP request failed!`). A 4.5 s delay passes before the fix (PHP 8.4).

## Fix and verification
Branch `fix-amp-with-options-timeout` (9ba91b81d05, 7.4, test-only): `timeout` 5 → 30. No assertion changed.
- Mutation: `HttpClientTrait::withOptions()` without the `mergeDefaultQuery()` line of ead59f44e47: the fixed test fails (`'/'` instead of `'/?b=c&a=a'`) on Amp 4, Amp 5, Curl and Native.
- Independent review: GREEN on 9ba91b81d05 (own delay of 6 s, own mutations, suite; Amp 5 only).
- Rate: 3 of the 389 Windows runs of 7.4 pushes that had the test (2026-12-10..23), plus one PR run.
- Not run on Windows.
- Running several HttpClient suites at once: give each its own `SYMFONY_HTTP_CLIENT_TEST_PORT`, below about 30000. `testBindToPort` binds to that port + 1819, and fails with `Address already in use` when it falls in Linux's ephemeral range (32768+).
