# Flaky-test patterns: codeigniter4/CodeIgniter4

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `ParseError: Unterminated comment` / `Unclosed '{'` / `Unclosed '('` in `system/CodeIgniter.php`, from `MockCodeIgniter.php:18`, random victim test, random-order workflow only (12 failures, 2026-09..12) | `AutoReview\CreateNewChangelogTest` ran `admin/create-new-changelog.php` in the checkout: it rewrites the file in place, then `git restore` writes it again, while other components load it | run the script on a copy in a temporary directory (`repro/changelog-test-copy/`) |
