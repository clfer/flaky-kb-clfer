# Windows repro

Moved here from `KNOWLEDGE.md` on 2026-12-25. Reproducing Windows-only flakes on a fork's GitHub Actions.
- The fork `clfer/symfony-fork` is public, so Windows runners are free. Actions is enabled.
- Branch `ci-windows-repro` (based on 8.2) has `.github/workflows/windows-repro.yml`. It copies the upstream `x86 / minimal-exts / lowest-php` setup (windows-2022, PHP 8.4.1 x86, minimal extensions) and loops `php phpunit $TEST_PATH --filter $FILTER` in two phases:
  - Phase A runs the tests alone.
  - Phase B runs them with every core busy.
  - Each failure is printed in a `::group::`, and each phase ends with a `PHASE A RESULT` or `PHASE B RESULT` line.
- **Reuse:** `workflow_dispatch` takes inputs `filter`, `path` and `iterations`. To trigger a run, either have the user dispatch it, or push a commit that changes the defaults.
- **Reading results:** use `mcp__github__actions_list list_workflow_runs resource_id=windows-repro.yml` and `get_job_logs`, both on clfer/symfony-fork.
- Upstream push workflows only run on branches named `*.*`, so repro and fix branches don't trigger the full Symfony CI.
- A Windows VM or Windows containers are impossible here (no /dev/kvm, Linux kernel).
- **Own copy per fix:** branch `ci-repro-<slug>` from `origin/ci-windows-repro`. Add your branch name to `on.push.branches`, or a push won't trigger the run. Push the fix on top as a second commit for the "after" run; both runs go in parallel.
- **Timing:** install ~1 min, Phase A ~5 min for 200 iterations of a 1 s test, Phase B ~25 min (CPU contention slows phpunit start-up a lot). `get_job_logs` returns 404 until the job has finished. The log is one long line: grep the saved file for `PHASE . RESULT`.
- **Before/after an upstream fix in one run:** add a matrix `variant: [current, pre-fix]` and a step `if: matrix.variant == 'pre-fix'` that runs `git apply -R .github/repro/<fix>.patch` (the patch is `git diff <upmerge>^1 <upmerge> -- <files>` on the repro base). The fix's own regression tests failing in every pre-fix iteration proves the revert took effect (fix #4, run 44956288177).
- **Prove the tests ran:** a filter that matches nothing exits 0. Print the `Tests:`/`OK (` line on success too (strip ANSI first: lines start with escape codes, so `^OK` misses).
- **A 0/N result does not clear a race**: the upstream job runs the whole `src\Symfony` suite in parallel, so its timing differs. Back a fix with a deterministic simulation of the mechanism.
