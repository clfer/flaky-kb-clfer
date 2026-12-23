# ux-09: `daisyui-5/drawer › opens the icon-only sidebar`

- Board record: `ux-09` · entry ids: `src/Toolkit/assets/test/browser/fixtures.ts › daisyui-5/drawer › opens the icon-only sidebar (light)#a4325c4d` and `(dark)` · cause `ux-toolkit-screenshot-render-flake` · repository: `symfony/ux` · base branch: `3.x`
- CI failures: `toHaveScreenshot`, 2 to 78 px, a count that changes between attempts, on every open-drawer test. 26 tests in 17 of the 85 runs of app-toolkit.yaml from 2026-12-05 to 12-23; 6 failed the retry too (3 of them on 3.x).

## Intent
The open drawer must render like its baseline in both themes, once the panel has slid in (`waitForSidebar` in `drawer.spec.ts`).

## Mechanism
- daisyUI sets `will-change: transform` on `.drawer-side > :not(.drawer-overlay)`. Chromium keeps the text of such a layer as it was first drawn, during the slide, at a fraction of a pixel, and does not draw it again at the end.
- Fingerprint: in the CI images (runs 50370875779, 50658753848) about 1,100 to 1,370 pixels differ slightly, nearly all on the text and icons of the panel; the rest of the page is equal.
- The triage's mechanism (no settle step) is refuted: the spec already waited for the animations and two frames on every failing commit.
- The baselines had such an offset too (blurry text): the exact position, 0 px, failed.
- Probably also why the spec has no RTL screenshot ("cause not found" in its comment): not tested.

## Deterministic repro
`node write-freeze-spec.mjs <worktree>` writes `zz-freeze.spec.ts`: the panel is held at 0, -20.25, -20.5 or -20.75 px while it is first drawn, then released. Before: 5 of 12 fail (62, 118, 118, 3, 3 px). After: 12 of 12 pass.

## Fix and verification
- Branch `fix-toolkit-drawer-screenshots`: `screenshot.css`, applied while Playwright captures, sets `will-change: auto` on the panel; the 10 open-drawer screenshots are updated. No tolerance, no assertion changed.
- Drawer tests 84 of 84 (3 repeats). Mutation: the panel moved by 1 px fails 4 of the 5 light open-drawer tests (about 1,500 px); the fifth is anchored to the right, a start margin does not move it.
- Independent review (2026-12-23, 31ef07e32): GREEN. Real slide held at 270 or 285 ms: 3 of 10 fail on base, 10 of 10 pass; the 1 px mutation fails all 10 open-drawer tests. Full Toolkit browser suite 5,150 of 5,169: 18 `daisyui-5` select and label screenshots fail the same way on base; `common/sortable` › sends no request when the item is dropped back in place failed 1 of 3 reruns, not run on base (also seen in CI jobs 155268232701 and 155484419886).

## Links
- Pattern row (KNOWLEDGE.md key Patterns): `toHaveScreenshot` with a count that varies
