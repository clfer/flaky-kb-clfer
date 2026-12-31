# odm-01: VectorSearchTest::testAtlasAutoEmbedding

- Board record: `odm-01` · entry ids: `Doctrine\ODM\MongoDB\Tests\Functional\VectorSearchTest::testAtlasAutoEmbedding#7a6e3116` and `#c5ea2e36` · repository: `doctrine/mongodb-odm` · base branch: `2.18.x`
- CI failures: 22 failed jobs in Atlas CI, 16 runs, 11 branches, 2026-12-18 to 12-30. 21 with `Embedding provider rate limit exceeded, retry later` (line 162, e.g. job 155158394640), 1 with `Timed out waiting for search indexes to become queryable after 120000 ms` (line 150, job 162281345467).

## Intent
A vector index with an `autoEmbed` field, declared through the ODM mapping, is accepted by the server and becomes queryable; a `$vectorSearch` built with `query()` and `model()` then returns hydrated documents, the ones that match the text. Read in the test body and in the pull request that added it (3024).

## Mechanism
`atlas-ci.yml` gives the same Voyage AI key to its three jobs. All 22 logs hold the body of Voyage's 429: the account has no payment method and is limited to 3 requests and 10K tokens a minute. A job makes exactly 2 requests (measured below): the five documents, then the query. So one run can make 6 requests, and a push of a stack of branches starts a dozen runs.
- The query is refused: Atlas Local does not try again, the aggregate fails (code 8, `UnknownError`).
- The documents are refused: Atlas Local tries again, for over a minute in most of the logs; once the index is ready the query is refused in turn, or the 120 s of the test run out.

The maintainer who added the key wrote in the same pull request that it has low limits. Fewer runs (upstream pull request 3129, merged on 2026-12-31) lower the odds only: on 2026-12-29 at 05:42 the push runs were cancelled and the pull request runs failed all the same.

## Deterministic repro
Atlas Local needs a CPU with AVX, so it runs on the fork. `ci-repro.yml` and `run.sh` go on a branch `ci-repro-*` on top of the fix, with `provider.php` and the base's SHA in `.repro/`; one job per variant. `provider.php` stands in for Voyage AI and refuses nothing (`before-none`), the query (`before-query`) or everything (`before-all`), with the test of the base.

Expected, test of the base: `before-none` passes with 2 requests; `before-query` fails at line 162 and `before-all` at line 150, with the messages of CI. With the fix, and `api.voyageai.com` pointed at 127.0.0.1: passes.

## Fix and verification
Branch `fix-voyage-rate-limit`: `.build/embedding-provider.php` answers in place of Voyage AI, `atlas-ci.yml` starts it and points Atlas Local at it, `AGENTS.md` gets one line. The script compares words, not meaning, so the test's query changes from "NoSQL document database" to "MongoDB database".

Runs on the fork `clfer/mongodb-odm-fork`, branch `ci-repro-voyage-rate-limit` (the fix's tree plus the repro files), 2026-12-31: [variants](https://github.com/clfer/mongodb-odm-fork/actions/runs/52896186925), [the fixed Atlas CI](https://github.com/clfer/mongodb-odm-fork/actions/runs/52896186933).

| Variant | Result |
|---|---|
| test of the base, nothing refused | passes, 2 requests |
| test of the base, query refused | fails at line 162, message of CI |
| test of the base, everything refused | fails at line 150 after 120 s, message of CI; 17 requests |
| fix, Voyage AI unreachable | passes 3 times of 3, then both `VectorSearchTest` classes (25 tests) |
| mutation: another query text is sent | fails, `assertSame` on the category |
| mutation: the query is not sent | fails, refused by the server |
| mutation: another path is sent | fails, refused by the server |
| mutation: the index is declared on another field | fails, refused by the server |
| fix, whole suite, the three jobs of `atlas-ci.yml` | pass (3326, 3326 and 3327 tests) |

No assertion removed or weakened. No longer checked: that the real models of Voyage AI work. Gained: the test runs on pull requests from forks, where it was skipped (seen in job 163325132386 of upstream).

Independent reviewer: GREEN on 1f806470. It read the runs above for the mutations, the repro and the suite, which the user accepted for this fix, since no server runs on the laptop.

Facts for another stand-in: Atlas Local wants each embedding as a base64 string of 32-bit little-endian floats (a JSON list is refused, and it tries again until the test times out), and sends `output_dimension` 1024.

## Links
- Pattern row: `targets/mongodb-odm/PATTERNS.md`
- PR: not opened yet
