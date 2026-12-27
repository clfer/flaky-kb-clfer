# inf-01: PHP 8.4 for the e2e scenarios of infection/infection, set up as its CI does (Xdebug off by default, production
# php.ini, expect). Build sf-php84 first (php84.Dockerfile).
FROM sf-php84
RUN pecl install xdebug > /dev/null && docker-php-ext-enable xdebug \
 && cp /usr/local/etc/php/php.ini-production /usr/local/etc/php/php.ini \
 && printf 'xdebug.mode=off\nmemory_limit=512M\n' > /usr/local/etc/php/conf.d/zz-ci.ini \
 && apt-get update -q && apt-get install -y -q expect moreutils procps > /dev/null
ENV TERM=xterm-256color
