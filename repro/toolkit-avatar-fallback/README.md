# ux-11: `shadcn/sidebar-12/default dark` and every Toolkit screenshot with an avatar

- Board record: `ux-11` (split from `ux-09`) · entry id: `src/Toolkit/assets/test/browser/examples.spec.ts › shadcn/sidebar-12/default dark#a4325c4d` · cause `ux-toolkit-avatar-image-fallback` · repository: `symfony/ux` · base branch: `3.x`
- CI failures: `toHaveScreenshot` with a fixed count per example: 66 px on sidebar-07/08/12/16, 36 px on avatar, 29 px on dropdown-menu/avatar, 63 px on user menus. All pass on retry, so most runs are green: 45 tests in 35 of the 85 runs of app-toolkit.yaml from 2026-12-05 to 12-23 (every shard log read, green runs included).

## Intent
Each Toolkit example must render like its committed baseline in both themes (`examples.spec.ts`, `testState()`). For an avatar: only the image once it is loaded, the fallback without an image.

## Mechanism
- `kits/{shadcn,flowbite-4,flowbite-5}/avatar/templates/components/Avatar/Image.html.twig`: the inline `onload` shows the image and hides the fallback found with `querySelector()`. The fallback comes after the image in the HTML. When the image loads before the parser reaches it, nothing is found and both stay visible. Product bug, a cached image is enough.
- Fingerprint: the actual image of run 50372501945 (shard 6, sidebar-07 default dark, 66 px) shows the image and `CN` side by side. The other counts are attributed from the repro, which gives the same numbers. `flowbite-5/avatar/bordered` (4 px, once) was not reproduced.
- The triage's idea (`maxDiffPixels`) would have hidden the bug.

## Deterministic repro
`pause-proxy.mjs <listen> <app> <ms>` forwards to the app and pauses each page just before its first fallback. App on 9890 (`php -S`, prod assets), proxy on 9889, `run-server` of the Playwright image on 3000, all in one network namespace; the specs need PHP with intl and Node in the same container (`sf-php84` plus both).
- 4000 ms: 7 of 8 unchanged screenshot tests fail (36, 36, 29, 15, 66, 66, 66 px), after the fix 8 of 8 pass. 400 ms is too short on a loaded laptop: the mocked image goes through Playwright's route handler.

## Fix and verification
- Branch `fix-toolkit-avatar-fallback`: the fallback hides itself in CSS (`group-has-[…avatar-image…:not(.hidden)]/avatar:hidden`), `onload` only shows the image. One regression test per kit writes the page in two parts with `document.write()`, the image loaded in between: 3 of 3 fail before, pass after.
- Fallback still visible when the image request fails: checked in the three kits (temporary probe). No assertion changed, no screenshot changed.
- 357 of 357 browser tests of the recipes that use an avatar. PHPUnit: 37 rendering snapshots updated (class and `onload` only); the 9 errors left are the zip extension missing from the local image.
- Independent review (2026-12-23, 2a8c41f93): GREEN. Mutations: a fallback never hidden fails 5 of 5 tests, one always hidden fails the two flowbite `placeholder` examples.
- Not run locally: the full Toolkit browser suite, `oxfmt` and `oxlint` (no AVX on this laptop); the fork's CI runs them.

## Links
- Pattern row (KNOWLEDGE.md key Patterns): `toHaveScreenshot` with a fixed pixel count
