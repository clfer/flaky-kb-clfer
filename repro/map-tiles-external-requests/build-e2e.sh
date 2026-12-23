#!/bin/bash
# Builds apps/e2e as the CI does, in sf-php84 (W = worktree). It edits composer.json files: git checkout them before a commit.
set -e
cd $W
php /usr/local/bin/composer install -q --no-interaction --ignore-platform-req='ext-*' 
php .github/build-packages.php
cd apps/e2e
printf 'APP_SECRET=df4c071596e64cc75a349456f2887ae2419ae650\nAPP_ENV=prod\n' > .env.local
php /usr/local/bin/composer global config --no-plugins allow-plugins.symfony/flex true
php /usr/local/bin/composer global require -q --no-interaction symfony/flex
php /usr/local/bin/composer update -q --no-interaction --no-dev --optimize-autoloader --classmap-authoritative --ignore-platform-req='ext-*'
php bin/console asset-map:compile
php bin/console ux:icons:warm-cache
