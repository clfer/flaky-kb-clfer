# google-cloud-php PR checklist (for flaky-test fixes)

Last verified: 2026-12-31 (gcp-02 fixer). **Re-verify before each PR.**

| Rule | Source |
|---|---|
| Target `main`. `Jwt/` is developed here; `googleapis/php-jwt` (formerly `firebase/php-jwt`) is its split, so no PR there. | default branch; `Jwt/composer.json` `extra.component.target` |
| **The PR opener and every commit author must have signed Google's CLA** (individual or corporate). Only the user can sign it. **Signed (user, 2026-12-23)**; the PR's `cla/google` check confirmed it for the commit's address (#9966). | `CONTRIBUTING.md`, "Contributor License Agreements" |
| **No `Co-Authored-By` trailer**: co-authors must be covered by the CLA too. Not checked: how the bot treats an AI co-author. No upstream commit with a Claude trailer found. | <https://opensource.google/documentation/reference/cla>; commit search, 2026-12-23 |
| PR title in Conventional Commits form, checked by CI. A test-only fix: `test(Jwt): …` or `chore(<Component>): …`. | `.github/conventional-commit-lint.yaml`; #9705, #9925 |
| No PR template; the bodies read are a short paragraph. | #9925, #9950 |
| Style: PHPCS 3 with `phpcs-ruleset.xml` and PHP CS Fixer 3 with the root `.php-cs-fixer.dist.php`, both clean. Both leave `dev/` out; PHPStan (`dev/sh/static-analysis`) covers `dev/src`. | `.github/workflows/lint.yaml` |
| No rule on AI-written contributions found in `CONTRIBUTING.md`. | `CONTRIBUTING.md` |

## Reading the PR's checks

Read on 2026-12-27.

- **`multi-approvers` is red on every new PR and is not a failure of the fix.** It stays red until two Google reviewers
  have approved (log: `this pull request has 0 of 2 required internal approvals`). When it is the only red check, the PR
  is waiting for the maintainers: nothing to fix. Seen on #9966; on the merged #9950 it failed three times, then passed
  after the second approval.
- **No unit test in the list means they have not run**, not that they passed: on #9966 the test, style and release
  workflows are `action_required`, until a maintainer allows them. The check runs do not show this; the workflow runs do:
  `gh api 'repos/googleapis/google-cloud-php/actions/runs?head_sha=<sha>' --jq '.workflow_runs[]|[.name,.conclusion]|@tsv'`.
