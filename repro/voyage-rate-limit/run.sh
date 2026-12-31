#!/bin/bash
# One variant of the repro, on a runner with Atlas Local on 27017 and its embedding endpoint on this host's port 8080.
BASE=$(cat .repro/base)
test=tests/Tests/Functional/VectorSearchTest.php
provider() { MODE=$2 php -S 0.0.0.0:8080 "$1" > /tmp/provider.log 2>&1 & pid=$!; sleep 1; }
phpunit() { echo "### $1"; vendor/bin/phpunit --filter "${F:-testAtlasAutoEmbedding}" 2>&1; echo "### exit $?"; }
case $1 in
before-*)
  git show "$BASE:$test" > "$test"
  provider .repro/provider.php "${1#before-}"
  phpunit "$1, test of the base"
  kill "$pid"
  grep -o 'PROVIDER [0-9]* .*' /tmp/provider.log | sort | uniq -c
  echo "calls: $(grep -c 'PROVIDER 200' /tmp/provider.log) answered, $(grep -c 'PROVIDER 429' /tmp/provider.log) refused"
  ;;
fix)
  provider .build/embedding-provider.php
  for i in 1 2 3; do phpunit "fix, run $i"; done
  F=VectorSearchTest phpunit "fix, both VectorSearchTest classes"
  ;;
mutation-*)
  stage=src/Aggregation/Stage/VectorSearch.php
  case $1 in
  mutation-query-text) sed -i "s/\$params\['query'\] = \$this->query;/\$params['query'] = 'chocolate cake';/" $stage ;;
  mutation-no-query) sed -i "s/\$params\['query'\] = \$this->query;/;/" $stage ;;
  mutation-query-path) sed -i "s/\$params\['path'\] = \$this->persister->prepareFieldName(\$this->path);/\$params['path'] = 'category';/" $stage ;;
  mutation-index-path) sed -i "0,/\$field\['path'\] = \$class->getFieldMapping(\$key)\['name'\];/s//\$field['path'] = 'other_' . \$class->getFieldMapping(\$key)['name'];/" src/SchemaManager.php ;;
  esac
  git diff --quiet src && { echo "MUTATION NOT APPLIED"; exit 1; }
  git diff -U0 src | grep '^[-+] '
  provider .build/embedding-provider.php
  phpunit "$1"
  ;;
esac
