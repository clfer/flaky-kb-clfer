# pma-06: HttpRequestTest::testCurl, HttpRequestTest::testFopen, HttpRequestTest::testCreate

- Board record: `pma-06` · cause: `httprequest-live-phpmyadmin-net` (8 entries) · repository: `phpmyadmin/phpmyadmin` · base branch: `QA_5_2`
- CI failures:
  - job 127736855893 (2026-11-06, code of `master`, pull request 20611): 7 data sets, `Failed asserting that null is true` / `is false` / `The request maybe has failed`
  - job 115191178444 (2026-10-13, code of `QA_5_2`, pull request 20303): `testFopen@1`, `Undefined offset: 0`. Another defect, see "Fixed upstream before"

## Intent
`HttpRequest` gives curl and the HTTP stream wrapper the right request, reads the status code of the answer, and returns true or the body for a 200, false for a 404, null for any other status or when there is no answer. Restated with the user on 2026-12-25: the old tests (data provider, and the CA path tests of 49c963542d and 214a2b6b34, 2017) also checked that curl, PHP and the site work, which is not phpMyAdmin's to test.

## Mechanism
The data provider requests `https://www.phpmyadmin.net/test/data` and `/test/nothing` for real. Without an answer, `curl()` and `fopen()` return null after their 10 s timeout, and every data set that expects a 200 or a 404 fails; the POST and the `nonexisting` ones expect null and pass.

Fingerprint: in job 127736855893 the progress line that holds the class took 119 s, the length of about 12 timeouts of 10 s; the 18 sibling jobs of the run passed. The site was out of reach from that runner for most of 2 minutes (`testFopen` got its answer for two data sets, `@0` and `@4`), so a retry would not help. Why it was out of reach is not known.

## Deterministic repro
Make the site unreachable for the unmodified test, in the `pma-php84` image, from the worktree:

    docker run --rm --user $(id -u) -v $PWD:$PWD -w $PWD --add-host www.phpmyadmin.net:192.0.2.1 pma-php84 \
      vendor/bin/phpunit --no-logging --no-coverage test/classes/Utils/HttpRequestTest.php

`192.0.2.1` never answers (10 s per request, as in CI); `127.0.0.1` refuses at once. Before the fix: the 7 data sets of the CI job fail with its messages (15 of 25 with the whole class: on `QA_5_2`, `testCurlCAPath` and `testCurlCAInfo` fail too, and `testFopen` for its three data sets). After it: the class passes, with `--network none` as well.

## Fix and verification
Branch `httprequest-options`, two commits:

1. `HttpRequest`: `getCurlOptions()`, `getStreamContextOptions()`, `getStatusCode()` and `response()` hold the decisions and are tested without a request; `curl()` and `fopen()` keep only the call.
2. `VersionInformation` can be given its `HttpRequest`; its test, which also requested the site, uses a mock.

Product bug found on the way and fixed in commit 1: in `fopen()` (used without the curl extension), the proxy settings replaced the `http` options of the stream context, so a POST left as an empty GET. Seen with a recording proxy on 127.0.0.1, before and after. `master` has the same code.

Removed: every live request; `testCurlCAPath` and `testCurlCAInfo`, which repeated `testCurl` (`curl()` ignored their last argument). No longer checked by a test: the calling code (that `curl()` and `fopen()` use these functions, that a real HTTPS request works, which one `create()` picks). Both paths were run once by hand against www.phpmyadmin.net: right answers.

Runs: both classes on PHP 7.2 and 8.4 without network; unit suite on PHP 8.4, 3246 tests, no failure. On Windows, with the site blocked: both classes 5 times on PHP 7.2 and 8.4, all green (fork run 51829017141). Mutations: 8 of 8 caught; the independent review (GREEN on 2a9884e219) caught 21 of 21 in the options, status, result and cache, and 0 of 4 in the calling code.

## Dropped fix
Branch `fix-httprequest-live`: the test started its own HTTPS server on 127.0.0.1, with a self-signed certificate. It worked and was reviewed, but the user dropped it: a server script and a certificate to test mostly curl and PHP. Difficulty in testing without the network was a sign that the class mixed building the request, sending it and reading the answer.

## Fixed upstream before
`testFopen@1`: `fopen()` read `$http_response_header[0]` of an empty array. Product bug, fixed upstream by 679a39777d (issue 20615, 2026-11-09), after the failing run. It came without a test; the new `testGetStatusCode` covers the case.

## Links
- Pattern row (`targets/phpmyadmin/PATTERNS.md`): `The request maybe has failed`
