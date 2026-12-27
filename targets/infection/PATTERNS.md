# Flaky-test patterns: infection/infection

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Failed to locate the main schema resource at` with a `schema.phpunit.de` address, e2e SymfonyBridge, 2026-12-17..19 | for PHPUnit 9 and older, Infection validates the configuration against the schema it declares, and downloads it when that is a URL (inf-01, `repro/e2e-symfony-bridge-schema/README.md`) | declare the schema of the installed PHPUnit; in a `simple-phpunit` project it is `vendor/bin/.phpunit/phpunit.xsd`, not `vendor/phpunit/phpunit/phpunit.xsd` |
