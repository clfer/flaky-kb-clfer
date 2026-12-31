# doctrine/mongodb-odm PR checklist

Each rule names its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-31 (odm-01 fixer), against upstream `2.18.x` at 2eaa641e.

## Upstream rules
| Rule | Source |
|---|---|
| **Target branch:** the current release line, `2.18.x` since 2026-12-28, not `3.0.x`. `2.19.x` is the default branch and takes features: choose the base by hand. Fixes, tests and tooling go to the patch branch. | `AGENTS.md`, "Commit and PR Conventions"; [contributor guide](https://www.doctrine-project.org/contribute/index.html); #3128, #3129 |
| **Nobody but the user decides to push or to open a pull request:** `AGENTS.md` asks agents not to push branches, open pull requests or post review comments on their own initiative. Ask the user before the first push of a fix branch, even to the fork. | `AGENTS.md`, "Agent etiquette" |
| **Title and commit:** a plain descriptive sentence, no invented JIRA key (`PHPORM-NNN` is for the maintainers). The guide asks for a subject under 50 characters and a body wrapped at 72 that says why. Pull requests are squashed or merged with ` (#N)`. | `AGENTS.md`; contributor guide; `git log upstream/2.18.x` |
| **Body:** the template's table (Type `bug/feature/improvement`, BC Break, Fixed issues), then `#### Summary`. | `.github/PULL_REQUEST_TEMPLATE.md` |
| **Small and reviewable:** speculative or low-value pull requests are closed. | `AGENTS.md`, "Agent etiquette" |
| **AI attribution:** no rule found; the user's trailer and footer apply. | `AGENTS.md`, contributor guide (both silent) |
| **Draft or not:** drafts are for asking guidance, none required; the user's default applies (not a draft). | contributor guide |
| Comments only where the code is tricky, and they say why. | `AGENTS.md`, "Code Conventions" |
| `AGENTS.md` is kept current in the same pull request when something it states changes. | `AGENTS.md`, first lines |
| Never silence a deprecation, notice, warning or risky test: the suite fails on them. | `AGENTS.md`, "Testing"; `phpunit.xml.dist` |

## Running tests
| Fact | Source |
|---|---|
| Every functional test needs a MongoDB server, and MongoDB 5 or later needs a CPU with AVX. **The user's laptop has none** (`mongod` stops with SIGILL): run them on the fork, in a branch `ci-repro-<slug>`, with `repro/voyage-rate-limit/ci-repro.yml` as a model. | odm-01 |
| Image for what needs no server: `docker build -t odm-php84 repro/voyage-rate-limit` (the test runner image plus `mongodb` and `bcmath`), then `vendor/bin/phpcs <file>` and `php -d memory_limit=2G vendor/bin/phpstan analyse <file>`. | odm-01 |
| Install: `COMPOSER_ROOT_VERSION=2.18.x-dev WD=$PWD <kb>/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'`. | odm-01 |
| Atlas tests (group `atlas`: search, vector search) run in `atlas-ci.yml` only, three jobs; `continuous-integration.yml` excludes them. | the two workflows |
| The clone is partial (`blob:none`): `git log -S` fetches every blob one by one and takes minutes. Use the commits API with `path=`. | odm-01 |

## User rules
Shared by every stack: `FIXER.md` steps 6 to 7, `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/doctrine/mongodb-odm/compare/2.18.x...clfer:mongodb-odm-fork:<branch>?expand=1&title=…&body=…`.
