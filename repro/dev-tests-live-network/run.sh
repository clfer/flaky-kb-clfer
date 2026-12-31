#!/bin/bash
# Runs PHPUnit of dev/ with one of the live hosts cut. Usage: run.sh <worktree> <mode> [phpunit arguments]
#   live            no change
#   packagist-down  packagist.org refuses the connection (cURL error 7, as in the CI logs)
#   raw-503         raw.githubusercontent.com answers "503 Backend.max_conn reached", as in the CI log
#   no-network      no network at all
wt=$(readlink -f "$1") mode=$2; shift 2
here=$(dirname "$(readlink -f "$0")")
git_dir=$(git -C "$wt" rev-parse --path-format=absolute --git-common-dir)
opts=(--rm -i -v "$wt:$wt" -v "$git_dir:$git_dir:ro" -v "$here:/repro:ro" -w "$wt" --user "$(id -u):$(id -g)" -e HOME=/tmp)
phpunit=(php dev/vendor/bin/phpunit -c dev/phpunit.xml.dist --colors=never "$@")
echo "# $(git -C "$wt" rev-parse --short=10 HEAD)$(git -C "$wt" diff --quiet HEAD || echo ' + local changes') | $mode | phpunit $*"
case $mode in
  live) docker run "${opts[@]}" sf-php84 "${phpunit[@]}" ;;
  packagist-down) docker run "${opts[@]}" --add-host packagist.org:127.0.0.1 sf-php84 "${phpunit[@]}" ;;
  no-network) docker run "${opts[@]}" --network none sf-php84 "${phpunit[@]}" ;;
  raw-503) docker run "${opts[@]}" --add-host raw.githubusercontent.com:127.0.0.1 sf-php84 bash -c '
      openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=raw.githubusercontent.com \
        -addext subjectAltName=DNS:raw.githubusercontent.com -keyout /tmp/key.pem -out /tmp/cert.pem 2>/dev/null
      cat /etc/ssl/certs/ca-certificates.crt /tmp/cert.pem > /tmp/ca.pem
      php /repro/server503.php /tmp/cert.pem /tmp/key.pem & sleep 1
      shift; php -d curl.cainfo=/tmp/ca.pem "$@"' _ "${phpunit[@]}" ;;
  *) echo "unknown mode $mode" >&2; exit 2 ;;
esac
