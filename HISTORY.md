# Where things were, and the split of the method

For whoever reads an older note, or plans the method's next steps. Moved here from `KNOWLEDGE.md` on 2026-12-25.

## Older places
**Older notes** (handovers, `repro/`, scan data, environment scripts) cite `KNOWLEDGE.md` by number, and files by their place before 2026-12-18:

| Old | Now |
|---|---|
| Sections 0 and 1 | `PROTOCOL.md`, `FIXER.md` |
| Section 2, section 2b | `CLOUD-FACTS.md`; "PHP 8.4 container" below; `WINDOWS-REPRO.md` |
| Sections 3, 4, 6b, 8 | `targets/<stack>/README.md`; general lessons: `PATTERNS.md` section 2 |
| Section 5 | "PR text" below |
| Section 6 | `targets/<stack>/PATTERNS.md` |
| Section 7 (fix log) | `targets/<stack>/FIXES.md`; the long notes of before 2026-12-18 are in this file's git history |
| `CONTRIBUTING-CHECKLIST.md`, `CONTRIBUTING-CHECKLIST-<name>.md` | `targets/symfony/CHECKLIST.md`, `targets/<stack>/CHECKLIST.md` |
| `env/<env>.sh` | `targets/<stack>/<env>.sh`, except `env/Default.sh` and `env/flaky-kb.sh` |

## The method split
- **Method split (user decision, done 2026-12-22):** the method files are edited in `clfer/flaky-kb` and reach this repository by the merge above, but for the trials above; this repository's other commits touch only analysis files, and nothing here is rebased (`PROTOCOL.md` section 0). Next steps, each in a session of its own:
  1. **Phase 2, shared topics in the method:** `topics/<name>/PATTERNS.md`, read by `flaky_scan.py` beside the other pattern tables. Topics: browser (an assertion after waiting for something else, a fixed pause against a short loader, a click before the page is ready); windows (slow process start against a timeout, timers that fire early, temp-name clashes, a test server not listening yet); phpunit (a guide to reading its logs: the PHPUnit lessons of `PATTERNS.md` section 2, message changes, parser and `scan.json` settings; linked from each PHPUnit brief). Extract the general mechanism and keep the target's row; move a root row that fits a topic. A new topic needs a mechanism seen in 2 projects and 3 rows that name no project; phpunit is the exception. Extend `pattern_rows`, `pattern_label` and their selftest; add `topics/` to `METHOD-PATHS` and the reading lists. Compare candidate briefs before and after. No separate repository until someone wants this knowledge without the method.
  2. **Phase 3, GitHub Pages for this repository:** done 2026-12-22 (key **Candidates page**; `board/PAGES-PLAN.md`).
