# infection/infection PR checklist

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-27 (inf-01 fixer), against upstream `master` at 1e22032.

## Upstream rules
| Rule | Source |
|---|---|
| **Target branch:** `master`, the only maintained one. | `.github/CONTRIBUTING.md` |
| **No AI attribution, anywhere:** no `Co-authored-by:` for an agent, no `Assisted-by:`, no "Generated with …" in the commits nor in the PR body. The Autoreview workflow fails the pull request on it. It replaces the user rules on the commit trailer and the PR footer: **no trailer, no footer**. | `AGENTS.md`, "Pull requests and review culture"; `.github/workflows/autoreview.yaml`, "AI agent attributions check" |
| **Title:** `type(scope): Sentence-case summary` (`fix`, `test`, `ci`, …; scope = a component: `phpunit`, `phpstan`, …). Squash merge: the PR title becomes the commit subject. | `AGENTS.md`, same section; #4037 |
| **Body:** the pull request template, every checklist item kept: the done ones ticked, the others left unticked. | `AGENTS.md`, same section; `.github/PULL_REQUEST_TEMPLATE.md` |
| **Smallest change that does the job;** name adjacent work and stop. Never a refactor with a behaviour change. | `AGENTS.md`, "Propose the smallest change that does the job" |
| A pull request that touches `src/` needs tests; a fixed bug needs a regression test. | `AGENTS.md`; `.github/CONTRIBUTING.md` |
| `make cs`, then `make autoreview`, then the test groups concerned. | `AGENTS.md`, same section |
| **Draft or not:** drafts are used while a pull request waits for another; no rule for the rest, so the user's default applies (not a draft). | `AGENTS.md`, same section |
| Labels are set by the maintainers (`Internal` and the component, for a test fix). | #4037 |

## Running tests locally
| Fact | Source |
|---|---|
| Image `infection-php84`: `docker build -t infection-php84 repro/e2e-symfony-bridge-schema` (the test runner image plus Xdebug and the `xdebug.mode=off` of CI), run through a copy of `php84.sh` that names it. | inf-01 |
| Unit tests: `vendor/bin/phpunit --group default --exclude-group e2e`. | `Makefile`, `test-unit` |
| e2e through PHPUnit: `vendor/bin/phpunit --group e2e`, `--filter '/<scenario>/'` for one. PHPUnit 12 does not split `--group integration,e2e` (the Makefile's default): "No tests executed!". It needs Xdebug: without it every scenario is skipped. | `Makefile`; `E2ETest::runInfection()`; inf-01 |
| e2e scenarios by script: `./tests/e2e_tests bin/infection '^\./<scenario>$'`. It stops at the first scenario that fails; the reason is in `tests/e2e/error.log`. | `tests/e2e_tests` |
| Two runs of one scenario need two worktrees: each writes in its own directory. | inf-01 |

## User rules
Shared by every stack: `FIXER.md` steps 6 to 7, `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- **Short PR body** (user, 2026-12-27): the template's headings and checklist, and inside them one to three plain sentences on what changes and why, as symfony's guidelines ask. No list of the checks we ran: they stay on the review page.
- Compare link: `https://github.com/infection/infection/compare/master...clfer:infection-fork:<branch>?expand=1&title=…&body=…`.
