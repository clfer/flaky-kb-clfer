#!/bin/bash
# Run a command in the cake-php84 image (cake-php84.Dockerfile) on the checkout $WD (default: $PWD), as the calling user.
# COMPOSER_PHAR=<file> adds Composer. DOCKER_OPTS holds more docker options, e.g. -e DB_URL=postgres://...
WD=${WD:-$PWD}
o=(--rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp -e COMPOSER_ROOT_VERSION=5.x-dev -v "$WD:$WD" -w "$WD")
c=$(git -C "$WD" rev-parse --path-format=absolute --git-common-dir) && [ "$c" != "$WD/.git" ] && o+=(-v "$c:$c")
[ -f "$COMPOSER_PHAR" ] && o+=(-v "$(readlink -f "$COMPOSER_PHAR"):/usr/local/bin/composer:ro")
# shellcheck disable=SC2086
exec docker run "${o[@]}" $DOCKER_OPTS cake-php84 "$@"
