# paratestphp/paratest PR checklist

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-26 (pt-01 fixer), against upstream `7.x` at 968195b.

## Upstream rules
| Rule | Source |
|---|---|
| **Target branch:** `7.x`, the default branch and the only maintained one. | `git branch -r`; `.github/workflows/ci.yml` |
| No `CONTRIBUTING.md` and no pull request template. The only written rule: run every check with `make` before opening a pull request (code style, PHPStan, tests; Infection on the diff with `make code-coverage`). | `README.md`, "For Contributors" |
| **Title and commit:** a plain imperative sentence, code names in backticks, no type prefix, no final period: "Fix PHPUnit output expectations". The maintainer squash-merges and appends ` (#N)`. | `git log upstream/7.x`; #1142, #1167 |
| **AI attribution:** accepted. The maintainer's own commits end with `Co-authored-by: Claude …`, and merged pull requests carry a "Generated with Claude Code" line. | `git log upstream/7.x`; #1149, #1150 |
| **Draft or not:** no rule; the user's default applies (not a draft). | — |
| **Do not touch the runner's scheduling or polling:** the maintainer refuses to alter "such a delicate part of ParaTest" before PHPUnit 14 brings its own parallel runner. A flaky test is fixed in the test. | [#1186](https://github.com/paratestphp/paratest/pull/1186), closed 2026-12 |
| PHP 8.4 syntax, tests included; CI runs 8.4, 8.5 and 8.6 with lowest and highest dependencies. | `composer.json`, `ci.yml` |

## Running tests locally
| Fact | Source |
|---|---|
| Image: `docker build -t paratest-php84 repro/batch-size-worker-race` (the test runner image plus `pcntl` and `pcov`), run through a copy of `php84.sh` that names it. | pt-01 |
| Install: `COMPOSER_ROOT_VERSION=7.x-dev WD=$PWD <kb>/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'` (needs a Composer phar, `KNOWLEDGE.md` key **Test runner**). | pt-01 |
| Suite: `php vendor/bin/phpunit --no-coverage --no-logging`, as CI does: 304 tests, 2 skipped, about 65 s, nearly all of it in `test/Unit/WrapperRunner`. | pt-01 |
| Two runs at once need two copies of the tree: the fixtures write under `test/fixtures/*/tmp` and `test/tmp`. | pt-01 |
| `vendor/bin/phpcs`, `vendor/bin/phpstan --memory-limit=512M`. PHPStan skips `test/fixtures/`. | `ci.yml`, `phpstan.neon` |

## User rules
Shared by every stack: `FIXER.md` steps 6 to 7, `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/paratestphp/paratest/compare/7.x...clfer:paratest-fork:<branch>?expand=1&title=…&body=…`.
