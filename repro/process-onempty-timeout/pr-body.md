| Q             | A
| ------------- | ---
| Branch?       | 7.4
| Bug fix?      | no
| New feature?  | no
| Deprecations? | no
| Issues        | -
| License       | MIT

`ProcessTest::testTimeoutWhenInputStreamOnEmptyProvidesNoInput()`, added in #69498, fails now and then on the Windows `x86 / minimal-exts / lowest-php` job: 9 times from December 16 to 22, on 7.4, 8.2 and 8.3 ([example](https://github.com/symfony/symfony/actions/runs/51049702711/job/157618406323)).

The test sets its 0.5 s timeout before `start()`, so the timeout also covers the start of the PHP child. When that takes longer on a loaded runner, either the process times out before it printed anything (`'ping'` expected, `''` got), or `start()` itself throws the `ProcessTimedOutException`.

The test now waits for the output of the child, then sets a timeout that ends 0.5 s later, so that only the wait on the empty input is timed. No assertion changes, and the test still fails when the fix of #69498 is reverted. Delaying the child or `start()` by 0.7 s fails all 4 data sets before this change, and none after. I did not run it on Windows.

Same cause as #69340.

🤖 Generated with Claude Code.  
Full analysis [artifact](https://claude.ai/artifact/XXX)

🙋 Reviewed before opening the PR.
