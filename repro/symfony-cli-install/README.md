# ux-12: symfony/ux CI, jobs without the Symfony CLI

- Board record: `ux-12` · cause: `ux-symfony-cli-not-installed` (entry `STEP shell: command not found#80437a44`) · repository: `symfony/ux` · base branch: `3.x`
- CI failures: 31 jobs, 2026-09-07 to 2026-12-18. 25 with `symfony: command not found` (Browser Tests, App Demo Native), listed by `flaky_scan.py seen`; 6 in App Toolkit with `Process from config.webServer was not able to start. Exit code: 127`: 110385697079, 114814658836, 128684016161, 129033606477, 155441248019, 155441387880.

## Intent
The four jobs prove that the UX packages work in real applications served by the Symfony CLI: Playwright tests in the browsers, HTTP checks of the demo and benchmark apps. The CLI is only a prerequisite. The fix must keep the same CLI (latest release) and the same server, and a broken package or page must still fail the job.

## Mechanism
- setup-php 2.41.0 (c91f2a26; the same code in f3e473d1 and eb7c497e), `src/scripts/tools/symfony.sh`: `get -s -n "" <url> | sudo tar -xz -C /usr/local/bin 2>/dev/null`, itself called with `>/dev/null 2>&1`. `get -s` in `unix.sh` is one `sudo curl -sL <url>`: anonymous, one try, no check of the HTTP status, no connection timeout. When `command -v symfony` then finds nothing, it logs "Could not setup symfony-cli" and the step succeeds (`fail-fast` is off by default).
- Fingerprint: that line is in the 29 logs still readable, before the failure.
- Why the request fails: GitHub's own incident reports (githubstatus.com) cover 20 of these 29 jobs.
  - 2026-11-08, 08:43-12:29 UTC (incident pyynvrm1vskw): 46.1% of release asset download requests failed; "Authenticated requests were largely unaffected". 9 jobs.
  - 2026-11-09, 05:10-08:15 UTC (c9px7cw2ghrs): 38.5% of recorded release downloads timed out, 76% at the peak. 10 jobs. The report corrects the live updates: some authenticated requests timed out too, among them repository archive downloads.
  - 2026-11-30 20:15 to 2026-12-01 18:40 UTC (6j7gctcffjyj): unauthenticated release downloads redirected to an expired link. 1 job.
- The four jobs of 2026-12-18 (20:36 to 22:24 UTC) waited 300.37 to 300.41 s. curl stops connecting after 300 s by default (`CURLOPT_CONNECTTIMEOUT`), but against one silent address Linux gives up first (134 s measured); against four it lasts 300.01 s. `github.com` has one IPv4 address, `release-assets.githubusercontent.com`, where the download is redirected, has four: likely a connection to that host that never opened. GitHub reports no incident on release downloads then, nor for the job of 11-27. General request errors cover the hour of the job of 10-01 (c8466lzvnmsv, 13:04-13:34 UTC) and of the three of 10-12 (93njd414rpbx, 11:51-12:41 UTC).
- In App Toolkit run 42465523107 (2026-11-08), jobs whose CLI installation failed got `HTTP/2 504` from `github.com/tailwindlabs/tailwindcss/releases/download/…` some 24 s later. These answers took about 11 s, like 10 of the 29 failed installations (11.1 to 11.5 s); the others failed within 3 s (11), after about 21 s (3), 56 s (1) or 300 s (4).
- setup-php prints nothing of the failed request, so the link between one job and one HTTP error is inferred from the times.

## Deterministic repro
`inject.sh` runs before setup-php: a `curl` in `/usr/local/bin` answers an error page for the release URL of the Symfony CLI, and a `gh` there fails the first two `gh release download`. Everything else reaches the real commands. The same step is added to the four workflows, on `3.x` and on the fix; the other workflows are removed from these two branches.

| Branch of clfer/ux-fork | Commit | Demo Native | Benchmarks | Toolkit | Browser Tests |
|---|---|---|---|---|---|
| `ci-repro-ux-12-before` (3.x dbdc6738c + injection) | a3d777e7d | 52591912323 | 52591912329 | 52591912332 | 52591912345 |
| `ci-repro-ux-12-after-2` (fix + injection) | 6a593f6a9 | 52596629016 | 52596628912 | 52596628840 | 52596628924 |
| `ci-repro-ux-12-mutation` (fix + `mutation.patch`, no injection) | d73221bfa | 52591996376 | 52591996287 | 52591996397 | 52591996349 |
| `ci-repro-ux-12-fix-5` (the fix alone, every workflow) | 91256cc45 | 52596920121 | 52596920019 | 52596920110 | 52596920256 |

The mutation branch is on top of cd52a0988, the fix before the page check: the later commit only adds the script to the path lists that start the workflows (`affected-packages.php`, three `app-*.yaml`). The same runs on that first version had the same results (`ci-repro-ux-12-after`, `-fix-2`). On `ci-repro-ux-12-fix-3`, a push that changes only the script (f7a8a623c) started the four workflows (cancelled once started).

A new branch whose commit is already on the remote gets no push run: push the fix under a commit of its own.

- Before: 16 of 16 jobs fail (1 + 1 + 8 + 6), with `symfony: command not found` or, in App Toolkit, `webServer … Exit code: 127`.
- After: 16 of 16 pass; each log shows two injected failures, then the CLI, and the tests ran (170 passed in each Browser Tests job, 5,172 in App Toolkit).
- Mutation: live requests throw, the native config is empty, the shadcn button loses its rounded corners. All four workflows fail with the CLI installed: App Demo Native at the check of the modal rule, App Benchmarks at its check of the pages, 4 of 8 Toolkit shards, 6 of 6 Browser Tests jobs.
- The fix alone: every workflow passes, Unit Tests (52596920044) and Code Quality (52596920224) included. Two `daisyui-5/drawer` screenshots of App Toolkit passed on retry only: the known flake of ux-09. The final commit has the same content and a longer message.

## Fix and verification
- Branch `fix-symfony-cli-install`: `.github/install-symfony-cli.sh`, called by the four workflows, downloads the same asset (`symfony-cli_linux_amd64.tar.gz` of the latest release) with `gh release download` and the job's token, up to 6 tries of 60 s at most, with 135 s of pauses in all. All tries fail: the step fails.
- Why not only a retry of the anonymous download: in the two longest incidents the anonymous path failed for hours, the authenticated one mostly did not.
- Why not without the CLI: `symfony serve` also passes the Mercure addresses of the Docker containers to the app; replacing it changes what the jobs run.
- No longer checked: nothing. Not covered: the other downloads of these jobs. In App Toolkit run 42465523107, 6 jobs without the CLI had already died on a 504 for the tailwind binary, so the fix would not have saved them; 3 Browser Tests jobs of 10-12 without the CLI stopped earlier, in the installation of the app (error not read).

## Links
- Pattern row: `symfony: command not found` in `targets/ux/PATTERNS.md`
- PR: not opened yet (branch `fix-symfony-cli-install` pushed to clfer/ux-fork, 2db013b0c; reviewed twice, GREEN)
