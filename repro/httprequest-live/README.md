# pma-06: HttpRequestTest::testCurl, HttpRequestTest::testFopen, HttpRequestTest::testCreate

- Board record: `pma-06` · cause: `httprequest-live-phpmyadmin-net` (8 entries) · repository: `phpmyadmin/phpmyadmin` · base branch: `QA_5_2`
- CI failures:
  - job 127736855893 (2026-11-06, code of `master`, pull request 20611): 7 data sets, `Failed asserting that null is true` / `is false` / `The request maybe has failed`
  - job 115191178444 (2026-10-13, code of `QA_5_2`, pull request 20303): `testFopen@1`, `Undefined offset: 0`. Another defect, see "Not fixed here"

## Intent
`HttpRequest`, through curl, `fopen` and `create()`, makes an HTTPS request whose certificate is verified with the CA bundle, and returns true or the body for a 200, false for a 404, null for any other status or when the host cannot be reached. Read from the data provider, the class, and the commits that added the CA path tests (49c963542d, 214a2b6b34, 2017).

## Mechanism
The data provider requests `https://www.phpmyadmin.net/test/data` and `/test/nothing` for real. Without an answer, `curl()` and `fopen()` return null after their 10 s timeout, and every data set that expects a 200 or a 404 fails; the POST and the `nonexisting` ones expect null and pass.

Fingerprint: in job 127736855893 the progress line that holds the class took 119 s, the length of about 12 timeouts of 10 s; the 18 sibling jobs of the run passed. The site was out of reach from that runner for most of 2 minutes (`testFopen` got its answer for two data sets, `@0` and `@4`), so a retry would not help. Why it was out of reach is not known.

## Deterministic repro
Make the site unreachable for the unmodified test, in the `pma-php84` image, from the worktree:

    docker run --rm --user $(id -u) -v $PWD:$PWD -w $PWD --add-host www.phpmyadmin.net:192.0.2.1 pma-php84 \
      vendor/bin/phpunit --no-logging --no-coverage test/classes/Utils/HttpRequestTest.php

`192.0.2.1` never answers (10 s per request, as in CI); `127.0.0.1` refuses at once. Before the fix: the 7 data sets of the CI job fail with its messages (15 of 25 with the whole class: on `QA_5_2`, `testCurlCAPath` and `testCurlCAInfo` fail too, and `testFopen` for its three data sets). After it: 25/25 pass, with `--network none` as well.

## Fix and verification
Branch `fix-httprequest-live`: the test starts its own HTTPS server on a free port of 127.0.0.1 (`test/test_data/https_server/`, a PHP script and a self-signed certificate valid until 2126), which answers as the site does. `composer/ca-bundle` reads `SSL_CERT_FILE`, so `HttpRequest` still verifies the certificate, with the one of the server as CA bundle. A plain `php -S` server has no TLS: it would have dropped that check.

No assertion removed or changed. No longer checked: that the CA bundle of the system accepts the certificate of www.phpmyadmin.net. The proxy of the environment is no longer read.

Mutations of `HttpRequest`, each fails the fixed test: 404 gives null (5 failures), other statuses give true (5), empty body (5), POST sent as GET (5), CA bundle ignored in `curl()` (12) or in `fopen()` (3). Not caught, before the fix either: `CURLOPT_SSL_VERIFYPEER` set to false, since no case has a bad certificate.

Runs: PHP 7.2 and 8.4 without network, on Windows 5 times each (fork workflow, branch `ci-repro-httprequest-live`); unit suite on PHP 8.4, 3252 tests, no failure. With `composer/ca-bundle` 1.2.0, the lowest version allowed, 15 of 25 fail (it reads `SSL_CERT_FILE` with `getenv()` only); no CI job installs it. Independent review: GREEN on 20cea5e072.

## Not fixed here
`testFopen@1`: `fopen()` read `$http_response_header[0]` of an empty array. Product bug, fixed upstream by 679a39777d (issue 20615, 2026-11-09), after the failing run.

## Links
- Pattern row (`targets/phpmyadmin/PATTERNS.md`): `The request maybe has failed`
