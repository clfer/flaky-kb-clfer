# Candidates tab: plan for a GitHub Pages version (2026-12-15), carried out on 2026-12-22

The old data of the board's database was deleted on 2026-12-23: the 3,438 rows of `data/cd/*`, their index and build, and the `cd-*` datasets. Left on the board: the 30 JSON files uploaded for it (29 MB), which the artifact tools refuse to delete while people outside the organization can open the board; nothing reads them. How the site works now: `board/README.md`.

Decided with the user on 2026-12-15. Counts measured at commit `a0db28b3`.

## What the tab is for
1. Choose the next cause to fix, by number of failures first.
2. See which repositories wait for a scan or a triage.
3. Optional: browse the other categories for missed patterns, or patterns worth pre-filtering.

Constraints: usable from several accounts, few tokens per update, no duplicated data beyond the minimum.

## Decisions
| # | Decision | Why |
|---|---|---|
| 1 | One global list sorted by failures; no grouping by repository on the tab | The user's main criterion |
| 2 | Runs are shown beside failures; the sort stays on failures | One cause has 7 failures in 2 runs, another 10 in 9 |
| 3 | Causes with 1 failure (27 of 68) are folded | The fixer gate needs 2, or 1 and a known pattern or sibling fix |
| 4 | One "All repositories" menu replaces the repository pills, on Flaky tests and Candidates | Pills impractical in use |
| 5 | A "Waiting" view on the Repos tab: to scan, to triage | Need 2 |
| 6 | No more work on the row synchronisation (shards, per-repo collections, row cap) | GitHub Pages removes the copy |
| 7 | Candidates and scan counters move to GitHub Pages, in a dedicated session | An artifact page cannot read GitHub files |
| 8 | Fix records and handovers stay on the artifact for now | Sessions write them live |
| 9 | Need 3 is served by the Pages version | Volume costs no tokens there |

## Step 1: the artifact page
Done on 2026-12-15 (decisions 1 to 5; the layout is described in `board/README.md` section 1). Left over:
- [ ] Postponed by the user: the `data/flaky/repos` counters (`pipe`) of symfony/symfony and vimeo/psalm, and a new record for symfony/ai.
- [x] (gone with the tab, 2026-12-22) `CD_OLD` in `board/index.html` maps three older groups (`triaged/ci`, `others/cisig`, `others/premature`) to "CI failure with no card": remove it once no row on the board carries them.
- Psalm is not in the list until its triage names causes.

## Step 2: GitHub Pages (plan approved by the user on 2026-12-22)
**Outcome:** the Candidates list is a public site that redeploys after each scan push. The private board keeps the Flaky tests, Repos and Handovers tabs.

**User decisions (2026-12-22)**

| Topic | Decision |
|---|---|
| Card with a board record | Once its pull request is open: `<owner>/<repo>#<id>`, linked to it. Before that: the board id as plain text. Never the board stage |
| Waiting view | On both: scan counters on the site, status-based view on the board's Repos tab. `pipe` writes go on |
| Fix records, handovers | Stay on the private board |
| Data format | JSON. Add a SQLite file only if the site must search every individual failure |
| Candidates tab of the private board (the artifact) | Kept, with its rows frozen, to compare until the user validates the site. Then dropped and replaced with a link to the site |
| Artifact machinery | Everything that exists only to feed the Candidates tab goes (list below) |
| Turning Pages on | The session, at step 3, with one `gh api` call |
| Search engines | `noindex` tag |

### What goes where
A commit touches method files or analysis files, never both.
- **Method:** edited in `/home/clem/DEV/clfer/flaky-kb`, `[M]` subject, pushed there.
- **Analysis:** edited here, `[A]` subject.
- **Both:** identity of `KNOWLEDGE.md` **Commit identity**, unsigned, `Co-Authored-By` trailer, no `Claude-Session:` line. No rebase, no force-push.

| File | Repository | Change |
|---|---|---|
| `board/pages/index.html`, `candidates.js`, `style.css` | method | New: the site's page |
| `.claude/skills/flaky-kb-board-refresh/SKILL.md`, `PROTOCOL.md` section 0 | method | Whoever writes `pr_url` on the board also adds the pull request to the file below |
| `flaky-scan/pull-requests.json` | analysis | New: board id to pull request, e.g. `{"fix-52": "symfony/symfony#69658"}` |
| `METHOD-PATHS` | method | Add `board/pages/`; the header says an analysis also holds `.github/workflows/` |
| `flaky-scan/flaky_scan.py` | method | New `pages --out <dir>` command and its selftests |
| `PROTOCOL.md` introduction | method | New "This analysis" key **Candidates page**; `.github/workflows/` among an analysis's own files |
| `board/README.md`, `flaky-scan/README.md` | method | The site, the `pages` command, a reference copy of the workflow |
| `.github/workflows/pages.yml` | analysis | New: build and deploy |
| `KNOWLEDGE.md` | analysis | Key **Candidates page** with the site URL; **Candidates data branch** and "Method split" updated |
| `board/PAGES-PLAN.md` | analysis | Step 2 replaced by this plan, then closed. It stays an analysis file |

Method files name no target, account or site URL.

### The page and its data
**Files that `pages` writes to `<out>/data/`**

| File | Content | Size today |
|---|---|---|
| `candidates.json`, `others.json`, `groups.json` | The rows `board-files` merges today, as plain `{meta: {…}, rows: […]}`. The artifact's `[{label, value}]` list and JSON-in-text fields go | 3,437 rows and cards, 4.6 MB (0.49 MB gzipped) |
| `realsig.json` | Real bug signatures, only counted today. `BOARD_DROPPED` fields removed; not merged across scan directories, so the total equals `meta.realsig` | 15,182 rows, about 20 MB before trimming (0.73 MB gzipped) |
| `pipe.json` | `to_classify`, `candidates` and `until` for each scan directory | small |

- `realsig.json` is fetched only when its section is opened.
- **Pull request links:** `pages` adds `pr` to each row and card whose board id is in `flaky-scan/pull-requests.json`, and refuses a malformed entry. The page builds the link itself, `https://github.com/<owner>/<repo>/pull/<id>`. GitHub turns `owner/repo#id` into a link only in issues, pull requests, comments and commit messages, not on a Pages site.
  - Full `owner/repo#id` references inside notes get the same link. A bare `#id` stays text, since its repository is not certain.
  - The file holds no state. A new pull request reaches the site with the commit that adds it. That commit's message must not write the reference, or GitHub would post a mention on the upstream pull request.
  - First fill: 30 of the 59 board ids shown today have their link in the public fix logs (`targets/*/FIXES.md`). The rest comes from one read of `pr_url` on the board. Ids with no pull request keep the board id.
- **Runtime:** plain `fetch` with relative URLs, so it works under `/<repository>/`. No `dash.*`, database or d3. A small date formatter and the page's own CSS variables replace what the artifact supplied.
- **Reused from `board/index.html`:** `cdModel`, `cdRow`, the card builder, the group templates, the repository menu (choice kept in `localStorage`) and the "Copy prompt" button.
- **Versions:** `pages` stamps the commit into the page and into the URLs of the JS, CSS and JSON files. The page compares its commit with the one in the data and shows "reload" when they differ.
- **Repository URL** for the commit link: from `GITHUB_REPOSITORY`. Without it (a local build), the commit is plain text.

**Artifact machinery that goes** (checked in the code). None of it is carried to the site, and all of it is deleted at step 5; the board data only with the user's yes.

| Where | What |
|---|---|
| `board/index.html` | The tab; the whole settings script (lines 1698-2076); the seven `cd-*` datasets; the `cd*` hooks in the repository menu; `CD_OLD`; reading JSON held in text fields |
| `flaky_scan.py` | `board-ops`; every `CD_*` constant and `cd_*` function (lines 3764-4110); the `_id` and `_h` row fields with `board_row_ids`, which only the database sync reads; `board-files` as a command, its merge moving into `pages`; their selftests (from line 5500) |
| Board database | `data/cd/*` (rows, index, lock, build, uploaded files) and the `cd-*` datasets |
| Docs | `board/README.md` section 2 whole (page upload in parts, row publication, initialisation, "a board of your own"), and the mentions listed in step 5 |

**What still uses the artifact (user decision):** the Flaky tests, Repos and Handovers tabs, so the board tools, `/flaky-kb-board-refresh`, the repository `decision` and the procedure for writing the board page all stay. That procedure moves from `board/README.md` section 2 (a) to a short section of its own.

Texts naming the Flaky tests tab or `board/index.html` are reworded on the site.

**Known difference:** 25 of the 41 "On the board" cards have no title of their own and borrow it from the private fix record. On the site they show their first test's name.

**Untrusted text:** excerpts, test names and branch names come from upstream CI, including contributors' pull requests. The page writes row data with `textContent` only and links only `https://` URLs. A CSP allows scripts, styles and data from the site itself only.

### Privacy
**What becomes more visible** (all of it is already public in this repository):
- test names, failure excerpts, job URLs, dates and counts;
- branch names, including contributors' (`user:branch`);
- triage notes and reasons, which sometimes describe pull request progress;
- causes, board ids, pull request links and fixer prompts;
- the scanner's own `status`. 92 rows say `fix-proposed`. This is not the board stage.

**Kept off the site:** board stages, fix records, handovers and the board URL.

**Guard:** `pages` stops when it finds `claude.ai/`, a session or scheduled-task id (`session_01…`, `cse_…`, `trig_…`, `local_<8 hex>-`) or a token (`gh?_…`, `github_pat_…`, `sk-ant-…`).
- It checks the decoded JSON strings, not the raw file. In raw JSON a line break is written `\n`, and that `n` hides an id that follows it.
- Selftests: an id after a line break is caught; PHP's `session_regenerate_id` is not.

**PAGES-PLAN step 2.1** (the Laravel note on pull request descriptions): nothing to reword. The rule is in `targets/laravel/`, which the site does not publish.

### Build and deploy
**`flaky_scan.py pages --out <dir>`**
1. Takes the scan directories from `state_dirs()`, keeping only those whose `scan.json` is tracked. This gives today's 17, without the untracked `flaky-scan/matomo/` or the four `selftest/configs/` directories.
2. Refuses to run when those directories have uncommitted changes. The check covers them only, so `_site/` does not trip it.
3. Classifies each directory once without saving `manual.json` (the existing `keep_inputs` option), then builds the candidates and `pipe` counts from that result. A scanner change therefore cannot block deploys through a rewritten `manual.json`.
4. Writes the data files, copies the page and runs the privacy guard.

**`.github/workflows/pages.yml`**
- **Trigger:** a push to `main` touching `flaky-scan/**`, `board/pages/**` or the workflow, and `workflow_dispatch`.
- **Build job** (`contents: read`, 20-minute limit): `ubuntu-24.04`, `actions/checkout@v7`, `selftest`, `pages --out _site`, `actions/upload-pages-artifact@v5`. A shallow clone is enough. Building the candidates for all 17 directories took 24 s locally.
- **Deploy job** (`pages: write`, `id-token: write`): needs the build, runs on `main` only, environment `github-pages`, `actions/deploy-pages@v5`.
- **Concurrency:** group `pages`, no cancelling of a running deploy.
- Generated files are never committed.

**A later change to the page:** commit and push it in the method clone. Then here: `git fetch method && git merge method/main`, `selftest`, `git push origin main`. The push starts the deploy.

### Steps
1. [x] **Freeze and record.** Write this plan into `board/PAGES-PLAN.md` step 2 and note in `KNOWLEDGE.md` that sessions no longer publish Candidates rows (analysis commit). The tab and its data stay as they are.
   - *Check:* the commit touches analysis files only.
2. [x] **Build the site in the method clone.** Page, `pages` command, selftests and docs. The page includes PAGES-PLAN step 2.3: other entries grouped by error message (at most 3 excerpts per entry), the real bug section and the waiting counters. The existing check that the page lists every `BOARD_GROUPS` pair (`selftest_board_groups`) covers both pages. *Checks before the push:*
   - `selftest` passes in the method clone, and in a scratch worktree of this repository with the method change merged. That worktree is never pushed and is removed afterwards.
   - `pages` builds there. Served under a subpath, the site opens with no console or CSP error.
   - Group counts on the page equal counts taken from the board files by a separate script, for all repositories, livewire and symfony.
   - A card shows its linked pull request when it has one, its board id otherwise.
   - A test name containing `<img src=x onerror=alert(1)>` shows as text.
3. [x] **Go live.** Turn Pages on (`gh api -X POST repos/clfer/flaky-kb-clfer/pages -f build_type=workflow`). Push the method. Merge it here, run `selftest`, add the workflow, `pull-requests.json` and the `KNOWLEDGE.md` changes in an analysis commit, then push.
   - *Check:* both jobs are green, the site shows the pushed commit, and there is no console error.
4. [x] **Compare with the artifact tab.** The tab shows the commit its rows were built from. In a scratch copy, build the site from the scan data of that same commit, so both pages show the same data. Compare every group count, the first 10 "To fix" cards and the repository menu. Each difference is fixed or explained. Then repeat the count check on the live site, and use it through at least one real scan push.
   - *Check:* that push redeploys the site without help, and **the user validates the site**. Until then the artifact tab is not touched.
5. [x] (uploaded files excepted) **Drop the artifact tab**, after the user validates the site.
   - **Page:** in a method commit, remove the tab and settings dialog from `board/index.html`. In the tab's place goes a "Candidates" link to the site. The page reads the address from a small board document (`data/flaky/links/candidates`), because a method file may not name the site. Untie the Flaky tests tab from it: the repository menu's sources and order, the `cd-groups` redraw and the `TABS` entry.
   - **Scanner:** remove everything in the table above, and the `board/index.html` half of the group check.
   - **Docs:** `board/README.md`, `flaky-scan/README.md` ("Candidates tab files" and "Candidates tab groups"), `flaky-scan/FAILURES-STORAGE.md`, `flaky-scan/fixer-prompt.md`, `PROTOCOL.md` (introduction, sections 0 and 1), `LOCAL.md` section 3, `CLAUDE.md`.
   - **Publish:** push the method, merge here, write the link document, then write the 3-tab page to the board, starting from the version stored at that time.
   - **Data:** ask the user before deleting the `data/cd/*` rows, the `cd-*` datasets and the uploaded files. Deletion cannot be undone. List the uploaded files from `data/cd/sync/files` first, since deleting that document loses the list. Leaving them all in place is harmless: they are private and nothing reads them.
   - *Check:* `selftest` passes in both repositories, the board shows 3 working tabs and a link that opens the site, its page `check` says `passed`, and `git grep` for `board-ops`, `board-files`, `data/cd`, `cd_`, `CD_`, `cd-`, `Candidates tab` and `settings view` finds nothing left over outside dated scan reports.
6. [x] **Close.** An analysis commit closes PAGES-PLAN (steps 1 and 2, `CD_OLD` included) and marks phase 3 done in `KNOWLEDGE.md`.

**If the site fails before step 5,** the old tab is still there and its rows can be updated again. After step 5, going back means reverting the method commits and re-initialising the rows.

### What approval covers
Steps 1 to 4: the commits and pushes to the `main` of both repositories, and turning Pages on. Reading `pr_url` on the board for the first fill is included. Step 5 waits for the user to validate the site, and deleting the board data needs a separate yes.

Sources: GitHub Pages limits, <https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits>.
