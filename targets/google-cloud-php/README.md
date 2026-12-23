# googleapis/google-cloud-php

Ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Test runs
- One component at a time, from its directory (e.g. `Jwt/`), with its own `composer.json`: `COMPOSER_ROOT_VERSION=$(cat VERSION) WD=$PWD <kb>/php84.sh php /usr/local/bin/composer update`, then `WD=$PWD <kb>/php84.sh php vendor/bin/phpunit`. `Jwt`: 137 tests, about 7 s.
- A sparse clone (`git sparse-checkout set Jwt .github dev`) is enough for one component.
