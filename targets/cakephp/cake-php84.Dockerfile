# docker build -t cake-php84 -f targets/cakephp/cake-php84.Dockerfile targets/cakephp   (after sf-php84, KNOWLEDGE.md "PHP 8.4 container")
# intl: required by CakePHP. pdo_pgsql, pdo_mysql: its test suite on PostgreSQL and MySQL.
FROM sf-php84
RUN apt-get update -q && apt-get install -y -q libicu-dev libpq-dev && docker-php-ext-install -j4 intl pdo_pgsql pdo_mysql
