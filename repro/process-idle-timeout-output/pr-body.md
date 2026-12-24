| Q             | A
| ------------- | ---
| Branch?       | 7.4
| Bug fix?      | no
| New feature?  | no
| Deprecations? | no
| Issues        | -
| License       | MIT

`ProcessTest::testIdleTimeoutNotExceededWhenOutputIsSent()` fails now and then on the Windows `x86 / minimal-exts / lowest-php` job: 4 times since the end of September, the last one on December 14 on 7.4 ([example](https://github.com/symfony/symfony/actions/runs/49377713222/job/151967554631)).

The test expects the 1 s general timeout to end the process, not the 0.5 s idle one. When the child or PHPUnit stalls for 0.5 s after the first output, the idle timeout is exceeded first (`A general timeout is expected.`). The general timeout is also set before `start()`, so a start that takes over 1 s throws from there.

Both timeouts are now set after the first output: 1 s for the idle one, and a general one that ends 0.1 s later. Only a stall of 1 s or more that starts within that first 0.1 s can still fail the test, which takes about as long as before. No assertion is removed, and the test still fails when the output read by `wait()` does not reset the idle timeout. Injected delays that give both CI messages before this change pass after it. I did not run it on Windows.

Same family as #69340 and #69960.

🤖 Generated with Claude Code.  
Full analysis [artifact](https://claude.ai/artifact/XXX)

🙋 Reviewed before opening the PR.
