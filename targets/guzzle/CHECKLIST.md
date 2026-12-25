# guzzle PR checklist (for flaky-test fixes)

Each rule names its source. Paths are in `guzzle/guzzle` on `8.6` (tip `d55f64a`, 2026-12-01; fork `clfer/guzzle-fork`). PR numbers are guzzle/guzzle PRs, read with the GitHub connector on 2026-12-04. **Re-verify before each PR**; edit this file only when something changed (update the date).
Last verified: 2026-12-04 (guzzle coordinator v1, stack setup); "Branches" on 2026-12-25.

Cloud environment: `guzzle-fork`; its Part 2, extra hosts and variable names are in `targets/guzzle/guzzle-fork.sh` (`CLOUD.md` section 4).

## Branches
| Rule | Source |
|---|---|
| **Target the latest 8.x branch, `8.8`** (PHP >=7.4,<8.7): fork from it, PR back from a fix branch. `7.19` is maintenance (PHP >=7.2.5,<8.7); `6.5` is end of life. Minors follow each other fast (8.7.0 on 2026-12-10, 8.8.0 on 2026-12-15): read the default branch and `README.md` again before branching. | `README.md` "Version Guidance" on `8.8`; default branch `8.8`; releases (2026-12-25) |
| A fix that applies to `7.19` too gets its own PR there; the maintainer opens some of these himself, the same day (#4104 on 8.6 / #4103 on 7.17, #3819 / #3820 for a flaky test) or once the test fails there (#4264 ports #3994 two months later). Ask the user before opening a `7.19` counterpart. | merged PRs #4103, #4104, #3819, #3820, #3994, #4264 |
| `8.9` and `9.0` are the next minor and major branches; `8.8` is merged up into them. Don't target them unless the flake exists only there. The maintainer may choose otherwise: #4242 (test-only) went to `8.9`. Test fixes are not ported down to an older 8.x (none of the 22 test-only PRs merged since 2026-07). | branch list and merge commits (2026-12-25); merged PRs |
| The contribution guide says nothing about branches or backports. | `docs/overview.md` "Contributing"; `AGENTS.md`; `guzzle/.github` `CONTRIBUTING.md` (2026-12-25) |

## PR text and commit
| Rule | Source |
|---|---|
| No PR template. Body = prose: the failing job (workflow, PHP version, OS) and message, the mechanism, why it is rare, how it was reproduced, what the change does and why the guarded regression is still caught. Code names in backticks. | `.github/` has no template; maintainer flaky fixes #3994, #3815, #3819 |
| Title: plain imperative sentence, code names in backticks (e.g. "Time only the attach in the ticking delayed request test", "Fix flaky stream handler timeout tests on slow CI runners"). | merged PRs #3994, #3815, #4104 |
| The maintainer (GrahamCampbell) already fixes flaky tests himself; outside PRs are often replaced by his own (#4093 → #4104, with credit) or left open (#4092, #4094). **Before a fix: search for an upstream fix of the same test** (e.g. `testDelayedRequestAttachesBeforeSiblingSelectTimeoutWhenTicking` was fixed by #3994 on 2026-10-25). | PRs #4093, #4104, #4092, #4094, #3994 |
| `CHANGELOG.md`: "Changes in behavior" need an entry in the unreleased section. Test-only fixes change no behavior: no entry (#3994, #3815 added none). | `AGENTS.md` line 55; PRs #3994, #3815 |
| Code: compatible with PHP 7.4; explicit character list for `trim()`/`ltrim()`/`rtrim()`; strict `preg_*` result checks; no locale-sensitive case functions (`strtolower()` etc.); and the other `AGENTS.md` "Code and tooling" rules. | `AGENTS.md` "Code and tooling" |
| PHPStan and PHP-CS-Fixer run only under PHP 7.4.x (`composer bin phpstan update`, `composer bin php-cs-fixer update`); the container has PHP 8.3, so CI checks them on the PR. | `AGENTS.md` lines 5-7; `.github/workflows/static.yml` |
| Markdown and PHPDoc prose wrapped at 80 columns, no em dashes. | `AGENTS.md` "Documentation" |
| cURL handler or connection-reuse changes: read `docs/contributing/curl-connection-reuse.md` first. | `AGENTS.md` "Contributor references" |

## Building and testing locally
| Rule | Source |
|---|---|
| Install: the `guzzle-fork` environment's setup script seeds Composer's cache for `guzzle/client-integration-tests` (dist-only, 403 behind the proxy) and runs `composer install --prefer-source` with `COMPOSER_ROOT_VERSION=8.8.x-dev` (cloud only). Locally use the value at the top of the branch's `ci.yml` (`8.8.x-dev` on `8.8`). | environment setup script; KNOWLEDGE.md key Cloud facts |
| Run: `./vendor/bin/http_test_server &` (Node 22), then `./vendor/bin/phpunit`; `tests/bootstrap.php` also starts the guzzle test server. Narrow with the test file and `--filter`. | `.github/workflows/ci.yml` steps "Start test servers", "Run tests"; `tests/bootstrap.php` |
| Unset the session's proxy variables when running tests: with them set, two `CurlFactoryTest` proxy tests fail every run (local only). | KNOWLEDGE.md key Cloud facts (2026-12-04) |
| CI matrix: Linux PHP 7.4-8.6 plus a lowest-deps job (PHP 7.4, `--prefer-lowest`), Windows (`windows-2025`) PHP 7.4-8.6. Timing tests fail mostly on Windows and slow runners. | `.github/workflows/ci.yml` jobs `build-lowest-version`, `build`, `build-windows` |
| Windows-only flakes: reproduce on the fork's Windows runners (KNOWLEDGE.md key Windows repro); Actions must be enabled on `clfer/guzzle-fork` first (not checked yet). | KNOWLEDGE.md key Windows repro |

## User rules
Shared by every stack (author, unsigned commits, trailer, PR footer, the user opens the PR from the board's `draft_link`): `FIXER.md` steps 6 to 7, with the values in `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/guzzle/guzzle/compare/8.8...clfer:guzzle-fork:<branch>?expand=1&title=…&body=…`.
