# googleapis/google-cloud-php

Ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Test runs
- One component at a time, from its directory (e.g. `Jwt/`), with its own `composer.json`: `COMPOSER_ROOT_VERSION=$(cat VERSION) WD=$PWD <kb>/php84.sh php /usr/local/bin/composer update`, then `WD=$PWD <kb>/php84.sh php vendor/bin/phpunit`. `Jwt`: 137 tests, about 7 s.
- A sparse clone (`git sparse-checkout set Jwt .github dev`) is enough for one component.
- `dev/` (job "Unit Tests: Dev Commands"), from the clone's root: `COMPOSER_PHAR=<phar> WD=$PWD <kb>/php84.sh php /usr/local/bin/composer update -d dev --ignore-platform-req='ext-*'`
  (about 3 min, it clones the gapic generator), then `WD=$PWD <kb>/php84.sh php dev/vendor/bin/phpunit -c dev/phpunit.xml.dist`. The whole suite
  reads the `src/` of every component: in a sparse worktree, first `git sparse-checkout set --no-cone '/*'` (49,000 files); without it the
  autoloader stops on `BigQueryStorage/metadata/descriptor_fix.php`. PHPCS and PHP CS Fixer leave `dev/` out.
- `dev/` tests with a live host cut: `repro/dev-tests-live-network/run.sh`.
