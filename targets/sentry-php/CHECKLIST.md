# getsentry/sentry-php PR checklist

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-25 (sen-02 fixer), against upstream `master` at 1f0fb7b.

## Upstream rules
| Rule | Source |
|---|---|
| **Target branch:** `master`. Fixes are not backported to 4.x unless they are security relevant; a backport can be asked for. | `CONTRIBUTING.md`, "Versioning Policy" |
| **PR template:** "Description", "Issues", "Reminders". An issue is not required: outside pull requests without one were merged in 2026-12, and the Validate PR workflow was removed. | `.github/pull_request_template.md`; #2479, #2474; #2413 |
| **Title and commit:** conventional commits, `fix(tracing): Keep …`. Maintainers squash-merge and append ` (#N)`. | the template; `git log upstream/master` |
| Tests with every behaviour change, under `tests/`. Shipped code runs on PHP 7.2. | `AGENTS.md` |
| `CHANGELOG.md` and `README.md` are not edited in a pull request. | `AGENTS.md`, "Docs And Release Notes" |
| `composer check`: php-cs-fixer, PHPStan, Mago, tests. A pull request that removes a Mago issue also lowers its count in `analysis-baseline.toml` (`mago --config=mago.toml analyze --generate-baseline`). | `composer.json`; `git log upstream/master -- analysis-baseline.toml` |
| No rule on AI tools found; #2479, merged, says it was prepared with one. | `AGENTS.md`, `CONTRIBUTING.md`, #2479 |

## Running tests locally
| Fact | Source |
|---|---|
| Install: `COMPOSER_ROOT_VERSION=dev-master WD=$PWD <kb>/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'` (needs a Composer phar, `KNOWLEDGE.md` key **Test runner**). | sen-02 |
| Suite: `WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --testsuite unit`, about 10 s, 71 tests skipped (no Excimer, FrankenPHP or RoadRunner in the image). | sen-02 |
| A `.phpt` test runs alone by its path. One data set: `--filter 'Class::method with data set #1'`. | sen-02 |
| php-cs-fixer on some files needs `--config=.php-cs-fixer.dist.php --path-mode=intersection --`. | sen-02 |

## User rules
Shared by every stack: `PROTOCOL.md` section 1 steps 6 to 7, `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/getsentry/sentry-php/compare/master...clfer:sentry-php-fork:<branch>?expand=1&title=…&body=…`.
