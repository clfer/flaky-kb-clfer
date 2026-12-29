#!/usr/bin/env bash
# Repro only: makes the download of the Symfony CLI fail, for setup-php and for gh alike.
set -euo pipefail

# Anonymous download: GitHub answers with an error page instead of the archive.
sudo tee /usr/local/bin/curl > /dev/null <<'SHIM'
#!/bin/bash
if [[ "$*" == *symfony-cli/symfony-cli/releases* ]]; then
    echo "$(date -u +%T) $*" >> /tmp/injected-curl.log
    echo '<html><body>504 Gateway Time-out</body></html>'
    exit 0
fi
exec /usr/bin/curl "$@"
SHIM

# gh: the first two release downloads fail, the next ones are real.
sudo tee /usr/local/bin/gh > /dev/null <<'SHIM'
#!/bin/bash
if [[ "$1 $2" == 'release download' ]]; then
    echo "$(date -u +%T) $*" >> /tmp/injected-gh.log
    if [ "$(wc -l < /tmp/injected-gh.log)" -le 2 ]; then
        echo 'injected failure of gh release download' >&2
        exit 1
    fi
fi
exec /usr/bin/gh "$@"
SHIM

sudo chmod 755 /usr/local/bin/curl /usr/local/bin/gh
command -v curl gh
