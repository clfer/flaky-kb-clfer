# inf-01: e2e SymfonyBridge (E2ETest::test_it_runs_an_e2e_test_with_success)

- Board record: `inf-01` · cause: `e2e-phpunit-schema-download` (3 entries) · repository: `infection/infection` · base branch: `master`
- CI failures: 5 jobs of 5 runs, 2026-12-17..19 (list: `flaky-scan/infection/causes.json`): `[Error] Failed to locate the main schema resource at 'https://schema.phpunit.de/9.6/phpunit.xsd'.`

## Intent
Infection must run on a project that has `symfony/phpunit-bridge` and no `phpunit/phpunit`: it finds `vendor/bin/simple-phpunit` by itself, runs the initial tests with it and kills the only mutant. Read in the scenario's `README.md` (issue 588), #595 which added it, `TestFrameworkFinder` and `expected-output.txt`. Nothing there is about a remote schema.

## Mechanism
The scenario runs PHPUnit 9.6. For PHPUnit 9 and older, `XmlConfigurationManipulator::validate()` checks the configuration against the schema it declares; PHPUnit 10 and later skip this. The fixture declared an `https://` address, so `DOMDocument::schemaValidate()` downloaded it on each run. When the site does not answer, Infection stops with `InvalidPhpUnitConfiguration`. The 5 logs show it: HTTP 522 (2 jobs), 504, 503, and one request that failed without a status.

## Deterministic repro
No patch: the site alone is made unreachable. Image: `Dockerfile` here (`sf-php84` set up as the CI does), run through a copy of `php84.sh` that names it.

    docker build -t infection-php84 <kb>/repro/e2e-symfony-bridge-schema
    composer install && composer --working-dir=tests/e2e/SymfonyBridge install
    DOCKER_OPTS="--add-host schema.phpunit.de:127.0.0.1" … ./tests/e2e_tests bin/infection SymfonyBridge
    DOCKER_OPTS="--add-host schema.phpunit.de:127.0.0.1" … vendor/bin/phpunit --group e2e --filter '/SymfonyBridge/' tests/phpunit/Console/E2ETest.php

Expected: before the fix, both fail with the CI message (script 5/5, E2ETest 1/1 here); after it, both pass (5/5, 1/1). Without `--add-host`, both pass before and after.

## Fix and verification
Fixture only: `noNamespaceSchemaLocation` is `./vendor/bin/.phpunit/phpunit.xsd`. `simple-phpunit` copies the schema of the PHPUnit it installs there; this project has no `vendor/phpunit/phpunit`, which the other scenarios use. The file is identical to the one the site serves.
- The file exists on the first run: Infection asks `simple-phpunit` for its version, which installs PHPUnit, before it validates. Checked with `vendor/bin/.phpunit` removed.
- Checked with the bridge 8.2.1 (what Composer installs today) and 7.4.26 (also allowed by the fixture). PHP 8.4 only, with `bin/infection`, not the PHAR.
- Independent review: GREEN on cdd8e1548 (2026-12-27); own repro, both mutations, E2ETest, the PHPUnit adapter's tests and the autoreview tests. The commit message alone was reworded since (d4e61ca77).
- Assertions removed, weakened or moved: none. No longer done: a real download of a schema. A schema given as a URL stays covered by `XmlConfigurationManipulatorTest` (`file://`, since #4044).
- Mutations, each fails the fixed scenario: `simple-phpunit` no longer looked for in `TestFrameworkFinder`; an attribute the schema does not allow in the fixture (the validation still runs).

## Left for the maintainers
- `SymfonyFlex` names the site too, but cannot fail: its `run_tests.bash` defines `run()` and never calls it, since #1365 (2020). The scenario checks nothing.
- A user's run on PHPUnit 9 or older with a schema address fails in the same way when the site is down.

## Links
- Pattern row: `targets/infection/PATTERNS.md`
- PR: https://github.com/infection/infection/pull/4050
