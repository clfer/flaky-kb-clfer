# The test runner image plus the two extensions of doctrine/mongodb-odm's CI.
FROM sf-php84
RUN apt-get update -q && apt-get install -y -q libssl-dev libsasl2-dev libzstd-dev libsnappy-dev libicu-dev pkg-config \
 && docker-php-ext-install bcmath && pecl install mongodb && docker-php-ext-enable mongodb
