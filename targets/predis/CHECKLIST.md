# predis/predis PR checklist (for flaky-test fixes)

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-23 (pd-01 fixer), against upstream `main` at 386cd7a.

## Upstream rules

| Rule | Source |
|---|---|
| **Target branch:** `main` (default). Other maintained-looking heads (`next`, `v2.x`, `v1.x`) get no fix here unless the test exists and failed there. | `.github/workflows/tests.yml` (`push` branches); `git branch -r` (2026-12-23) |
| **No PR template and no CONTRIBUTING file**, although `README.md` asks to "adhere to issue and pull request templates": only issue templates exist. Body: problem, cause, fix in plain prose. | `README.md` "Reporting bugs and contributing code"; `.github/` (2026-12-23) |
| Commit/PR title: capitalized imperative sentence, no prefix, no trailing period (e.g. "Fix error counter tests failing under Relay"). Maintainers squash-merge and append ` (#N)`. | `git log upstream/main` |
| No CHANGELOG entry for a test-only fix. The check "Changelog" then fails unless a maintainer sets the label `no-changelog`: expected, nothing to do. | #1807 and #1826 (tests only, label set); #1819 and #1821 (ours, merged with the check red); job `changelog` of `.github/workflows/linters.yml` (2026-12-25) |
| Linters: php-cs-fixer (`.php-cs-fixer.dist.php`), PHPStan on `src` and on `tests` (`phpstan-tests.dist.neon`), parallel-lint, spellcheck. | `.github/workflows/linters.yml` |
| Tests run on PHP 7.2 to 8.6: no newer syntax. | `.github/workflows/tests.yml` |
| No AI/LLM contribution policy found; `AGENTS.md` only covers adding commands. | `AGENTS.md`, `.github/` (2026-12-23) |

## Running tests locally

| Fact | Source |
|---|---|
| Install: `COMPOSER_ROOT_VERSION=dev-main WD=$PWD <kb>/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'`. | pd-01 |
| Redis, same image as CI: `docker run -d -p 127.0.0.1:6379:6379 -e TLS_ENABLED=no -e REDIS_CLUSTER=no -e PORT=6379 -e REDIS_PASSWORD=foobar redislabs/client-libs-test:8.12.0 --enable-debug-command yes --enable-module-command yes --save "" --requirepass foobar`. Without `REDIS_PASSWORD` the image's own health check stops the server after some seconds. | `.github/docker-compose.yml`; pd-01 |
| Search, JSON and other module tests: `DOCKER_OPTS="-e REDIS_STACK_SERVER_PORT=6379" WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --group realm-stack [<file>]` (the group is excluded by default; since Redis 8.0 the modules are in the core server). | `tests.yml`, `phpunit.xml.dist`; pd-01 |
| **One Redis per run:** the tests flush the database, so two runs that share a server break each other. For parallel runs, one container per port. | pd-01 (two false JSON failures) |
| PHPUnit 9.6: `--repeat N` works here. | pd-01 |
| Relay runs (`phpunit.relay.xml`): PHP 8.0 with the Relay nightly, as in CI, and its own Redis: `repro/saddex-relay-expired-members/relay80.Dockerfile` and `with-redis.sh`. Install the dependencies with that image (`composer update`), and run a whole suite with `php -d memory_limit=-1`. In CI: PHP 8.0, and 8.6 since 2026-12-18 at the latest; no Relay build for 7.2. CI installs the latest Relay nightly, so a new build can break tests with no change in predis: compare with the last run before it. | pd-03 |

## User rules
Shared by every stack (author, unsigned commits, trailer, PR footer, the user opens the PR from the board's `draft_link`): `FIXER.md` steps 6 to 7, with the values in `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/predis/predis/compare/main...clfer:predis-fork:<branch>?expand=1&title=…&body=…`.
