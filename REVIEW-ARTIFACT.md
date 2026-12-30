# Review page for a flaky-test fix

A private page that presents the test, its flakiness and the resolution, so the user can review a fix before opening
the PR (user rule, 2026-12-07). This file belongs to the method (`METHOD-PATHS`). The format follows two pages made
by hand in 2026-12, and was shortened on 2026-12-27; change it when a review shows a section is missing or unused.

## When and where
- **Written only once the reviewer answered `GREEN`, published only once the page reviewer has checked it**: the order is in
  `FIXER.md`, "Before the pull request" (the board stage becomes `green` in the write that sets `review_url`). Not for
  `investigating`, `fix-proposed`, `rework`, `on-hold` or rejected candidates. A fix that goes back to `rework` and returns
  to `green` republishes the same page.
- One page per board record, published by the fixer as a **private artifact** (the session's artifact tools,
  `PROTOCOL.md` section 0 **Board tools**: `publish_version`, or the `Artifact` tool). Title:
  `<board id> <TestClass>::<testMethod>`.
- Its URL goes in the board record's `review_url` and, when the analysis has a PR footer (`KNOWLEDGE.md` key **PR text**),
  in the footer of the PR body in `draft_link`; nowhere else: never in a repository, a commit or a handover.
- The page is first for the user's review, then for the readers of the PR that links it: the user shares it publicly
  before opening the PR (a session cannot change the sharing). So write nothing on it that must stay private.
- Everything on the page comes from the fixer's verified material (job logs, the diff, the repro and mutation
  results). A claim that was not checked is shown as not checked.

## Content, in this order
Sections 1, 2, 4, 5, 6 and 7 are on every page; the parts marked *when useful* only when the reader would miss them.
1. **Verdict.** Three sentences at the top: what the test guards (the board record's `intent`), what made it
   unstable, what the fix changes. Then 3-4 key figures: failures / runs in the window, branches or jobs hit, repro
   before → after, mutation check result. The only place that repeats what the rest of the page says.
2. **The cause: the code, in the order it runs.** Trimmed excerpts with `path:lines` at the failing SHA, only of what carries
   the mechanism: the test, the product code, the fixture or data provider that holds the timing or the data. Highlight the
   lines that matter; one sentence above each excerpt says why.
3. *When useful:* **what the test checks**, when the excerpts of section 2 don't show it. Numbered steps, those inside the
   asserted or measured window highlighted. Several related tests: one column each. A sequence diagram when two actors and time
   are involved (client and server, job and queue, test and clock).
4. **The CI failures.** The occurrences used as evidence: date, branch, job link, the failing value; when there are many,
   their count and dates, then the few the diagnosis rests on. *When useful:* a true-scale chart of a numeric value against
   the bound; the flake and the real bug the test exists for, side by side, when both show the same symptom.
5. **Evidence ledger.** One row per claim the diagnosis relies on: the claim, its source, the data, and a tag
   (`holds` / `weak` / `refuted` / `not checked`). Include the mechanism's fingerprint in the failing logs
   (`PATTERNS.md` section 2, "A repro shows sensitivity, not the cause"). *When useful:* the hypotheses ruled out, those a
   maintainer would think of.
6. **The resolution.** The diff. The mutation check (what was broken in the product code, and that the fixed test fails). The
   injected repro before and after. What is no longer checked, or "nothing"; what was not checked. *When useful:* a small table of
   the candidate fixes, with a column "still catches the real bug?" (where a fix that only silences the failure shows);
   always there when the record has an `other_pr_url` (someone else's draft is one of them, with why ours differs) and for the
   **Windows-load fallback** (`FIXER-CASES.md`): the real fix of commit 1 as above, its cost (time added, extra steps), the
   decision to move the tests to `transient-on-windows` and who made it, then commit 2's diff; the table lists both, and
   the page says that dropping commit 2 keeps the real fix.
7. **Sources.** Run and job ids, SHAs, PR numbers, and the repro in the analysis repository, with two links: "Repro
   notes: `repro/<slug>/` in `<owner>/<repo>`." / "Notes de reproduction : `repro/<slug>/` dans `<owner>/<repo>`." The
   path links to the folder on `main`, the name to the repository (private repository: the path alone, as text). No
   session ids.

**A branch that stays red** (`FIXER.md`, "Fails every time"): the same sections, with these differences.
- 1: what the job proves when green, what broke it, what the fix changes. Key figures: red since, red runs, jobs hit, before → after.
- 4: the last green and the first red run, side by side, and what changed between them (commits, or the versions installed).
- 6: the job without and with the fix, in place of the mutation check and the injected repro; a real bug has its new test there.

## Length
(User decision, 2026-12-27; limit raised from 600 the same day: it led to shortcuts that made pages harder to read.) The aim is
a page that is easy to read, not a short one.
- **Limit: 800 words**, counted on the English text by `page_check.py` (tables count, code and drawings don't). It is no target: a simple case needs fewer. A complex case may go over: the reply to the user says why.
- **For a maintainer who doesn't know the case:** whole sentences, every step of the reasoning, and what a cited commit, issue or
  function has to do with it.
- **Too long:** take out a whole fact, never squeeze the sentences that stay.
- **Goes first:** a fact told twice (the verdict aside), a section with nothing to say, the history of the investigation, a
  hypothesis ruled out that changes nothing.
- **Never goes:** the cause, its evidence, the fix, what is no longer checked, what was not checked.

## Form
- **Fixed parts** (user rule, 2026-12-24): the draft holds `<!--icon-->` first inside the element that holds the page's id (no id row: right before the `<h1>`) and `<!--controls-->` in the header's first row. `python3 board/page_check.py build <draft> --repo <owner>/<repo> > <page>` puts in the site's drawing, linked to the analysis repository (`--private`: no link), and the EN/FR and light/dark controls. The page's own `<style>` sets `header{--ctl:<text colour>;--ctl-on:<background>}`, its colours with `light-dark()`, `:root{color-scheme:light dark}` with the `data-theme` overrides, and `html[lang=en] .fr,html[lang=fr] .en{display:none}`. Every passage exists in class `en` and in class `fr`; code, identifiers and log excerpts stay as they are.
- **Checked by** `python3 board/page_check.py check <page>`: fixed parts, both languages, private text, outside resources, length. No `error` before the page reviewer reads it.
- **Tab icon:** `icon: "beaker"` on every publish, whatever the test is about.
- **Read on a phone first:** one column, code blocks scroll horizontally, diagrams and charts drawn in SVG or HTML
  that fits the width (no ASCII art). Light and dark themes.
- Check the published page once at 390 px width (screenshot) before giving the link; fix overlaps.
- **Republishing** a page the user already shared: the checked draft replaces it with its `base_version` and its current
  sharing (`shared_live`), so what is published is public at once.
- Self-contained (no external data); the design guidance of the artifact tool applies.

## Done when
The page reviewer has checked the page, `review_url` is set on the board record with `review_read` (`"owner"` for a new page, which is private) and `review_title` (the artifact's title), in the same write as the
`green` stage, and the reply to the user gives the page link, with a reminder to share the page publicly before
opening the PR when its footer links it.
