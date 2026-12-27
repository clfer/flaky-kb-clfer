# pma-07, pma-07-master: CI step `scripts/generate-mo` (`po/km.po`)

- Board record: `pma-07` · entry id: none (the scan had not seen these runs) · repository: `phpmyadmin/phpmyadmin` · base branch: `QA_5_2`
- Not a flaky test: from 2026-12-26, every job that generates the translations stops before its tests. First seen in the checks of phpmyadmin/phpmyadmin#20737, e.g. [PHP 8.1 with PHPUnit 10](https://github.com/phpmyadmin/phpmyadmin/actions/runs/51951815033/job/160625187041):

    po/km.po:13737: a format specification for argument 1 doesn't exist in 'msgstr'
    po/km.po:13896: a format specification for argument 1 doesn't exist in 'msgstr'
    msgfmt: found 2 fatal errors

## Intent
`generate-mo` compiles every language with `msgfmt --check`, so that a translation whose `%s`-style placeholders do not match its source string fails the build and is never shipped (named ones such as `{name}` are not checked). Read in the script; the check must stay as strict.

## Mechanism
- `scripts/generate-mo` runs `msgfmt --check` on each `po/*.po`. It refuses a translation that lacks a placeholder of its source string, but skips the entries marked `fuzzy`.
- For a new source string, gettext proposes the translation of a similar one and marks it `fuzzy`. `Create version %1$s` had been given the translation of `Last version`, and `Select "%s"` that of `Select all` (both strings still exist): no placeholder, not even the right meaning.
- 5e3cb155fe (Weblate, Khmer, 2026-12-26) removed the mark from both without changing the texts.

## Deterministic repro
The PHP images have no gettext:

    printf 'FROM debian:trixie-slim\nRUN apt-get update -qq && apt-get install -y -qq --no-install-recommends gettext >/dev/null\n' | docker build -t pma-gettext -
    docker run --rm -u $(id -u):$(id -g) -v $PWD:/app -w /app pma-gettext ./scripts/generate-mo --quiet

| Commit | Result |
|---|---|
| 5e3cb155fe^ | the 96 languages compile |
| `QA_5_2` at 13ac7fbede | exit 1, the CI message |
| fix-km-po-format 08a72e96f5 | exit 0, the 96 languages compile |
| the fix, with the placeholder of another Khmer translation removed | `msgfmt` fails: the check still works |

## Fix and verification
**Outcome (2026-12-27): do not repeat this fix as a pull request.** phpmyadmin/phpmyadmin#20744 and #20745 were closed: translations are changed on Weblate, where a maintainer corrected `Create version %1$s` on `master` (231366aba3). `QA_5_2` compiles at e78b265e4b, both entries fuzzy. `Select "%s"` was missed on `master`: at 60a94a42dd `resources/po/km.po:1485` still stops the CI, to be marked "Needs editing" on Weblate. Rule: `targets/phpmyadmin/CHECKLIST.md`. What the two pull requests did:

Put `fuzzy` back on the two entries and keep the texts. Users see the two strings in English, as before. A maintainer marked 20 Tamil entries (48d84d5cdc, 2025-01-27) and one Uyghur entry (a2e0282658, through Weblate, 2026-11-03) as fuzzy after format errors, both on `QA_5_2`. Unit suite on PHP 8.4 with the compiled translations: 3348 tests, no failure, 57 skipped. Independent review: GREEN on 08a72e96f5.

## `master` (pma-07-master)
Same break in `resources/po/km.po`, from 1433a64502; phpmyadmin/phpmyadmin#20738 and #20739 fail there for that reason. The script is `bin/generate-mo`, 97 languages. Same fix, own branch: the two files have different paths, so the merges of `QA_5_2` do not carry it.

| Commit | Result |
|---|---|
| 1433a64502^ | exit 0 |
| `master` at 5ae9073ce2 | exit 1, the CI message (lines 1264 and 1484) |
| fix-km-po-format-master b3df16f6cb | exit 0 |
| the fix, with either mark or another Khmer placeholder removed | exit 1 |

Unit suite on PHP 8.4 (`memory_limit=-1`): 5811 tests, no failure, 49 skipped. Independent review: GREEN on b3df16f6cb.

## Still red after the fix on `QA_5_2`

The PHP 7.2, build-release and analyse-php jobs of `QA_5_2` already failed before 5e3cb155fe for other reasons (phpmyadmin/phpmyadmin#20736).

## Links
- Pattern row: `targets/phpmyadmin/PATTERNS.md`, `a format specification for argument 1 doesn't exist in 'msgstr'`
- PRs, both closed: phpmyadmin/phpmyadmin#20744 (`QA_5_2`), phpmyadmin/phpmyadmin#20745 (`master`)
