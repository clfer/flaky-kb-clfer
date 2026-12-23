# CodeIgniter4 PR checklist (for flaky-test fixes)

Last verified: 2026-12-23 (cig-01 fixer), on `develop` 701cf7ba10. **Re-verify before each PR.**

| Rule | Source |
|---|---|
| Bug fixes, test fixes included, target `develop`; enhancements target the next minor branch (`4.8`). | `contributing/pull_request.md` "Branching"; PR template; #10726, #10020, #10169 (base `develop`) |
| **Every commit must be GPG-signed**, with the author's own key; a `Signed-off-by` line is not enough. This is an upstream exception to the unsigned rule (`PROTOCOL.md` section 1 step 6a): only the user can sign, before the first push (`git commit --amend --no-edit -S`), which avoids a force-push. After the push, `gh api repos/<fork>/commits/<branch> --jq .commit.verification` must say `valid`; `bad_email` with the noreply address: the user turns on "Keep my email addresses private" in the GitHub email settings (cig-01). | `contributing/pull_request.md` "Signing", `contributing/signing.md`; PR template |
| PR title: `<type>: …` (feat, fix, chore, docs, perf, refactor, style, test). Test-only fix: `test: …`. | PR template; #10726, #10020 |
| PR body: "Description" (what and why), then the template's checklist. | `.github/PULL_REQUEST_TEMPLATE.md` |
| At most three open PRs per contributor without write access, drafts included. | `CONTRIBUTING.md` |
| AI help is allowed without disclosure; the contributor reviews, understands and tests the change, and says what was tested. PRs without human review are not accepted. | `CONTRIBUTING.md` |
| One change per PR. No superficial comment in the code. | `contributing/pull_request.md` |
| A bug fix comes with a test that fails without it. An existing test is not weakened. | `AGENTS.md` "Tests" |
| No changelog entry for a test-only change (the list covers breaking changes, features, messages, behaviour, deprecations, major bug fixes). | `contributing/pull_request.md` "Changelog" |
| Run only the narrow test file and file-scoped checks, and report which ones ran. | `AGENTS.md` "Focused validation" |
| Code runs on PHP 8.2 and later. | `composer.json` |
