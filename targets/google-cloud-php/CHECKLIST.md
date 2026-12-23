# google-cloud-php PR checklist (for flaky-test fixes)

Last verified: 2026-12-23 (gcp-01 fixer). **Re-verify before each PR.**

| Rule | Source |
|---|---|
| Target `main`. `Jwt/` is developed here; `googleapis/php-jwt` (formerly `firebase/php-jwt`) is its split, so no PR there. | default branch; `Jwt/composer.json` `extra.component.target` |
| **The PR opener and every commit author must have signed Google's CLA** (individual or corporate). Only the user can sign it. **Signed (user, 2026-12-23)**; the PR's CLA check confirms it for the commit's address. | `CONTRIBUTING.md`, "Contributor License Agreements" |
| **No `Co-Authored-By` trailer**: co-authors must be covered by the CLA too. Not checked: how the bot treats an AI co-author. No upstream commit with a Claude trailer found. | <https://opensource.google/documentation/reference/cla>; commit search, 2026-12-23 |
| PR title in Conventional Commits form, checked by CI. A test-only fix: `test(Jwt): …` or `chore(<Component>): …`. | `.github/conventional-commit-lint.yaml`; #9705, #9925 |
| No PR template; the bodies read are a short paragraph. | #9925, #9950 |
| Style: PHPCS 3 with `phpcs-ruleset.xml` and PHP CS Fixer 3 with the root `.php-cs-fixer.dist.php`, both clean. | `.github/workflows/lint.yaml` |
| No rule on AI-written contributions found in `CONTRIBUTING.md`. | `CONTRIBUTING.md` |
