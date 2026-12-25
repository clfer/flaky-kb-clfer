# The test runner image plus Excimer: docker build -t sentry-php84-excimer repro/excimer-first-sample
FROM sf-php84
RUN pecl install excimer && docker-php-ext-enable excimer
