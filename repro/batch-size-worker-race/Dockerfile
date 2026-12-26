# The test runner image plus the extensions of paratest's CI: docker build -t paratest-php84 repro/batch-size-worker-race
FROM sf-php84
RUN docker-php-ext-install pcntl && pecl install pcov && docker-php-ext-enable pcov
