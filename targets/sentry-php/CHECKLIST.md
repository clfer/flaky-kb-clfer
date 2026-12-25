# getsentry/sentry-php PR checklist (for flaky-test fixes)

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-25 (sen-01 fixer), against upstream `master` at 1f0fb7b.

## Upstream rules

| Rule | Source |
|---|---|
| **Target branch:** `master` (default, where CI runs on push). `4.x` and older get no fix here unless the test exists and failed there. | `.github/workflows/ci.yml`; `git branch -r` |
| **PR template:** `### Description` (what changed and why), `#### Issues`, `#### Reminders`. Keep the headings, no filler. An issue link is asked for, but test fixes are merged without one (#2345). | `.github/pull_request_template.md`; [code submission](https://develop.sentry.dev/sdk/getting-started/standards/code-submission/) |
| **PR title and commit:** `<type>(<scope>): <Subject>`, capitalized imperative subject, no final period, 70 characters at most; lines of 100 at most. `test:` for a test-only change. PRs are squash-merged. | [commit messages](https://develop.sentry.dev/engineering-practices/commit-messages/) |
| **AI attribution:** the footer `Co-Authored-By: Claude <noreply@anthropic.com>`, exactly (no model name), and no other AI marker in the commit. | code submission, "AI attribution" |
| "Create PRs as drafts" upstream; the user's rule is no draft (`KNOWLEDGE.md` "PR text"): open it when it is ready. | code submission, "Pull requests" |
| No CHANGELOG or README edit: both are written at release time. | `AGENTS.md` "Docs And Release Notes" |
| PHP 7.2 syntax, tests included. PHPUnit 8.5 or 9.6. | `composer.json`, `AGENTS.md` |
| Linters: php-cs-fixer, PHPStan and Mago (`composer check` runs them with the tests). | `composer.json`, `static-analysis.yaml` |

## Running tests locally

| Fact | Source |
|---|---|
| The profiler tests need the `excimer` extension, absent from `sf-php84` (they are skipped): build `repro/excimer-first-sample/Dockerfile` and run through a copy of `php84.sh` that names that image. | sen-01 |
| Install: `COMPOSER_ROOT_VERSION=dev-master WD=$PWD <kb>/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'`. Tests: `php vendor/bin/phpunit [<file>]`, about 10 s for the whole suite. | sen-01 |
| PHPStan and Mago in the image **without** Excimer: with the real extension PHPStan reports 2 false errors in `src/Profiling` (it no longer reads `stubs/`). | sen-01 |
| PHPUnit 9.6: `--repeat N` works here; 20000 repeats of a short profiler test take seconds. | sen-01 |

## User rules
Shared by every stack (author, unsigned commits, trailer, PR footer, the user opens the PR from the board's `draft_link`): `PROTOCOL.md` section 1 steps 6 to 7, with the values in `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/getsentry/sentry-php/compare/master...clfer:sentry-php-fork:<branch>?expand=1&title=…&body=…`.
