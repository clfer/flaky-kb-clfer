# Flaky-test patterns: paratestphp/paratest

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `actual size 3 matches expected size 2` in `testWrapperRunnerHandlesBatchSize`; before 2026-12-05, a row of 30 or more failures of `WrapperRunnerTest` that starts with it | the runner gives a class to the first free worker, so how many classes each worker runs depends on their speed; the faster one fills its batch and is restarted (pt-01, `repro/batch-size-worker-race/README.md`) | in the fixture, a worker waits in its nth class until every worker has started n classes; never assume an even split, and leave the runner alone |
