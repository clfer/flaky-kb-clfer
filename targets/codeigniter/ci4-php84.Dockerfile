# docker build -t ci4-php84 -f targets/codeigniter/ci4-php84.Dockerfile targets/codeigniter   (after sf-php84, KNOWLEDGE.md "PHP 8.4 container")
# intl: required by CodeIgniter4. bc, procps: required by .github/scripts/run-random-tests.sh and its test.
FROM sf-php84
RUN apt-get update -q && apt-get install -y -q libicu-dev bc procps && docker-php-ext-install -j4 intl pcntl
