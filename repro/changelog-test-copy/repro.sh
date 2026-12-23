#!/bin/bash
# Usage, from a CodeIgniter4 checkout with its dependencies: repro.sh <pages>   (in the PHP container)
# Holds admin/create-new-changelog.php for 3 s with only the first <pages> x 4096 bytes of system/CodeIgniter.php written,
# as a reader of the file sees it in the middle of file_put_contents(), and runs one test of another component meanwhile.
set -u
script=admin/create-new-changelog.php; mark=$(mktemp -u); saved=$(mktemp); cp "$script" "$saved"
trap 'cp "$saved" "$script"; rm -f "$saved" "$mark"' EXIT
PAGES=$1 MARK=$mark php -r '
$f = "admin/create-new-changelog.php"; $s = file_get_contents($f);
$hold = "    if (str_ends_with(\$path, \"CodeIgniter.php\")) {\n        file_put_contents(\$path, substr(\$output, 0, " . 4096 * (int) getenv("PAGES") . "));\n        touch(\"" . getenv("MARK") . "\");\n        sleep(3);\n    }\n";
$s = str_replace("    file_put_contents(\$path, \$output);\n", $hold . "    file_put_contents(\$path, \$output);\n", $s, $n);
$n === 1 || exit(1); file_put_contents($f, $s);' || { echo "injection failed"; exit 2; }
php vendor/bin/phpunit --no-coverage --do-not-cache-result tests/system/AutoReview/CreateNewChangelogTest.php --filter 'patch update' > "$saved.culprit" 2>&1 & pid=$!
for _ in $(seq 100); do [ -e "$mark" ] && break; sleep 0.05; done
[ -e "$mark" ] || { echo "the script did not reach the rewrite"; cat "$saved.culprit"; exit 2; }
echo "== victim, during the rewrite"
php vendor/bin/phpunit --no-coverage --do-not-cache-result tests/system/Autoloader/AutoloaderTest.php --filter testLoadHelpers 2>&1 | grep -E "Error|CodeIgniter.php:|^OK|^Tests:|No tests"
wait $pid; echo "== CreateNewChangelogTest"; grep -E "^OK|^Tests:|No tests|skipped" "$saved.culprit"; rm -f "$saved.culprit"
