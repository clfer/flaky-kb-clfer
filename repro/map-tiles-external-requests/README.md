# ux-10: symfony/ux Map browser tests, `page.goto` load timeout on Firefox

- Board record: `ux-10` · cause: `ux-map-firefox-goto-load-timeout` (6 entries, signature `8db81b86`) · repository: `symfony/ux` · base branch: `3.x`
- CI failures: jobs 115027273027, 110731096792, 112649244048, 117810671074, 126462961612, 151264076850 (Leaflet), 109552485468 (Google). Message: `Error: page.goto: Test timeout of 30000ms exceeded.`, call log `navigating to "http://localhost:9876/ux-map/…", waiting until "load"`.

## Intent
The tests check that the Leaflet and Google controllers draw the map and its elements (markers, popups, shapes) from what `ux_map()` renders, in each browser (174b837e9; test bodies). No assertion looks at the tile images or at the tile server.

## Mechanism
- `apps/e2e/assets/controllers.json` loads the Map controllers lazily (`"fetch": "lazy"`). Once loaded, Leaflet requests tiles from `tile.openstreetmap.org` (default of `LeafletOptions.php`), and Google requests its API and static files.
- In Firefox, `load` waits for these requests (Google probe: DOMContentLoaded at 5.7 s, `load` at 10.3 s, after the API files). In Chrome, `load` has already fired (2.2 s, both events together). One stalled request therefore blocks `page.goto()` for 30 s in Firefox only.
- Fingerprint: Firefox only, Map only (no other package has a `page.goto` timeout in the scan), another test each time. The pending request itself was never seen in a CI trace (artifacts kept 7 days, all expired): root cause **likely**. Why a request stalls on the runner is not known.
- Same job as 151264076850: `Lyon marker should be hidden#da39a3ee`, `Test timeout of 30000ms exceeded.` with no failing step. Possibly the same stall, not shown; not a member.

## Deterministic repro
`run.sh` serves the built app in its own network namespace and resolves the given hosts to `blackhole.mjs`, which accepts connections and never answers. Build once per worktree: `build-e2e.sh`, run through `php84.sh` (`W` = worktree, `SYMFONY_REQUIRE=7.4.*`), after `pnpm install --frozen-lockfile` in `node:22`.

    ./run.sh <worktree> <out> hole firefox-latest tile.openstreetmap.org Leaflet
    ./run.sh <worktree> <out> hole-g firefox-latest maps.gstatic.com,fonts.gstatic.com,fonts.googleapis.com Google

| Stalled hosts | Browser | Before | After |
|---|---|---|---|
| OSM tiles | Firefox | 2/2 fail with the CI message (basic map, circles) | 9/9 pass, 0 connections to the host |
| OSM tiles | Chrome | 1/1 pass (basic map) | 9/9 pass |
| Google static files | Firefox | fails with the CI message | passes |
| `maps.googleapis.com` | Firefox | fails with the CI message | still fails, on the content assertion |
| none | Firefox | 9/9 and Google 1/1 pass | 9/9 and Google 1/1 pass |

## Fix and verification
- Branch `fix-map-browser-tests-external-requests`, two test files. Leaflet: `page.route()` answers the tiles with an empty SVG, `load` kept. Google: `waitUntil: 'domcontentloaded'`, and 20 s instead of 5 s on the content assertion.
- **Slow Google API script** (first review, CHANGES-NEEDED): `load` also absorbed a slow script. With `maps/api/js` delayed by 12 s (`page.route`), base passes on Firefox, `domcontentloaded` alone fails (`element(s) not found`), the 20 s wait passes on Firefox and Chrome.
- **Rejected: `domcontentloaded` for Leaflet** (the triage's idea). The controller imports `leaflet.min.css` lazily, and in Firefox `load` waits for it. With that file delayed by 2 s (`page.route`), polygons and polylines fail on Firefox with `domcontentloaded` (`toHaveCount`, expected 1 popup, received 0) and pass 9/9 with the fix.
- **Same race in Chrome, before any change:** with the 2 s delay the same two tests fail on `chrome-latest`. Not seen in CI, not in this fix.
- Mutations (Firefox, on the built controller, `MOUNT`): no drawing created → 8/9 fail (basic map draws nothing); `doCreateMap()` throws → 9/9 fail; the Google loader throws → its test fails.
- What is asserted is unchanged; the Google assertion waits longer. No longer exercised: the download of real tiles.
- Fork CI on 018b2b3fc: 6/6 Browser Tests jobs pass (166 tests each, `chrome-lowest` included), JavaScript Formatting and Linting pass (`oxfmt` and `oxlint` do not run on this laptop, no AVX).
- Independent review: CHANGES-NEEDED (slow Google script, above), then GREEN.
