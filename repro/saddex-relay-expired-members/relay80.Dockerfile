# PHP 8.0 with the Relay nightly, as in the CI of predis/predis: docker build -t predis-relay80 - < relay80.Dockerfile
FROM php:8.0-cli
ARG RELAY=dev
RUN apt-get update -q && apt-get install -y -q git unzip uuid-runtime libck0 libzstd1 liblz4-1 ca-certificates || (sed -i 's|deb.debian.org|archive.debian.org|' /etc/apt/sources.list* ; apt-get update && apt-get install -y git unzip)
RUN pecl install igbinary msgpack && docker-php-ext-enable igbinary msgpack
RUN set -e; A=$(uname -m | sed 's/_/-/'); mkdir /tmp/relay; \
 for sfx in ""; do u="https://builds.r2.relay.so/$RELAY/relay-$RELAY-php8.0-debian-$A$sfx.tar.gz"; echo "$u"; if curl -fsSL "$u" -o /tmp/r.tgz; then break; fi; done; \
 tar xzf /tmp/r.tgz --strip-components=1 -C /tmp/relay; ls -la /tmp/relay; \
 U=$(cat /proc/sys/kernel/random/uuid); sed -i "s/00000000-0000-0000-0000-000000000000/$U/" /tmp/relay/relay*.so; \
 cp /tmp/relay/relay-pkg.so $(php-config --extension-dir)/relay.so || cp /tmp/relay/relay.so $(php-config --extension-dir)/relay.so; \
 cp /tmp/relay/relay.ini $PHP_INI_DIR/conf.d/zz-relay.ini; ldd $(php-config --extension-dir)/relay.so; php --ri relay
RUN git config --system --add safe.directory '*'
