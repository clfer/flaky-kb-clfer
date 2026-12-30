#!/usr/bin/env python3
"""Deterministic flaky-test backlog builder for symfony/* GitHub Actions (default: symfony/symfony).

A GitLab project is read when scan.json has a "gitlab" block (gitlab_source.py, no token).
Other repositories use their own state directory (--dir) whose scan.json sets "repo" and,
optionally, a "parser" block (see PARSER_OPTIONS); without them the symfony/symfony behaviour is unchanged.

Pipeline (each step reads/writes files under --dir, so any agent can resume; derived files go to the
git-ignored <dir>/out/, inputs and manual.json are committed):

  collect      gh API  -> cache/runs, cache/jobs, cache/logs   (needs `gh` with repo read access)
  ingest-mcp   GitHub MCP JSON dumps -> same cache             (for agents that only have MCP tools)
  parse        cache/logs -> failures.jsonl + runs.jsonl       (pure, offline; keeps records of jobs not in cache;
                                                               never reads the backlog; --strict drops the records
                                                               a cached full log no longer gives; incremental:
                                                               cache/parse/ keeps each job's records, --full)
  classify     failures.jsonl + manual.json -> out/backlog.json + out/STAMP   (offline; --repo checks fixes)
  link         `gh api search/issues` -> manual.json links (cached in ../.cache/search/<owner>_<repo>/)
  report       out/backlog.json -> out/BACKLOG.md              (pure, offline)
  resolve      UNATTRIBUTED jobs: tail -> annotations -> full log -> none (RESOLVE.md)
  candidates   out/backlog.json -> out/candidates/*.md + README.md (one brief per open flaky candidate)
  annotate     manual fields -> manual.json (+ out/backlog.json)
  alerts       mass failures and CI steps that may be flaky, maintained branches that stay red (out/alerts.json, by
               classify): list, or --close one -> alerts.json
  claim        board record of a cause or entry -> causes.json / manual.json of origin's main, committed and pushed
  close        entries of a merged fix -> fixed in every manual.json of origin's main, with its fix-log row
  release      a fix that ended unmerged: its board record off the causes and open entries of origin's main
  fix-states   every board record's coarse state -> fix-states.json of origin's main, for the site
  holds        the repositories the user put on hold on the board -> scan.json of origin's main
  seen         "run already classified? / error already seen? / already fixed?" lookups
  upstream-changes  open causes whose test changed upstream since it last failed: fixed by someone else? (--repo)
  backfill     fixed_by commit of each recorded pull request that has none (needs --repo, an upstream clone)
  pages        committed scans + board/pages/ -> the public Candidates site (--out; no --dir)
  all          parse + classify + report + candidates
  next         the causes to fix next, spread over the stacks (/flaky-next), or the start prompt of one
  nightly      `scan` of every state directory, one commit on origin's main (the scheduled workflow)
  scan-all     `scan` and `scan-report` of every state directory, several at a time, nothing committed (a local session)
  trials       method changes tried here ([T] commits) and not ported to the method yet
  rebuild-check  out/backlog.json == what the committed inputs alone give (temp dir)?
                 --from-cache: failures.jsonl and runs.jsonl == what today's parser gives from the cached logs?
Readers of out/backlog.json re-classify first when out/STAMP (hash of the inputs + this script) is stale.

Determinism: no wall-clock in outputs, every list is sorted, the time window is
an explicit --since/--until, and network results are cached on disk, so the same
cache always produces byte-identical failures.jsonl and out/ files.
A command that runs for more than 10 s prints a progress line to stderr every 10 s; --quiet turns it off.
Stdlib only (Python >= 3.12).
"""
from __future__ import annotations

import argparse
import collections
import functools
import glob
import gzip
import hashlib
import json
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

PROGRESS_EVERY = 10  # seconds between two progress lines, and before the first one
_ACTIVE_STEPS = []  # the RunStep objects running now, outermost first


class RunStep:
    """`with RunStep(label, total) as st:`, `st.done += 1` per item, `st.note` for more: what the progress line shows.
    The loop only counts; progress_heartbeat prints."""

    def __init__(self, label, total=None):
        self.label, self.total, self.done, self.note = label, total, 0, ""

    def __enter__(self):
        self.start = time.monotonic()
        _ACTIVE_STEPS.append(self)
        return self

    def __exit__(self, *exc):
        _ACTIVE_STEPS[:] = [x for x in _ACTIVE_STEPS if x is not self]

    def text(self, now):
        count = f" {self.done}/{self.total}" if self.total is not None else f" {self.done} done" if self.done else ""
        return f"{self.label}{count}{f' ({self.note})' if self.note else ''}, {now - self.start:.0f} s"


def with_progress(label, items):
    """The items, counted as a RunStep: an item counts as done when the next one is asked for."""
    items = list(items)
    with RunStep(label, len(items)) as st:
        for x in items:
            yield x
            st.done += 1


def with_progress_of(label, total, results):
    """The results of an iterator of `total` items, counted as they come (ordered_map)."""
    with RunStep(label, total) as st:
        for x in results:
            st.done += 1
            yield x


def progress_line(now):
    """The line for the steps running now, or None: nothing runs, or for less than PROGRESS_EVERY seconds."""
    active = list(_ACTIVE_STEPS)
    if not active or now - active[0].start < 0.9 * PROGRESS_EVERY:  # 0.9: the timer starts just before the step
        return None
    return "... " + " > ".join(x.text(now) for x in active)


def progress_heartbeat():
    """Print progress_line to stderr every PROGRESS_EVERY seconds, from a daemon thread: a line also comes while one
    long call blocks the loop. stdout holds results only. Not started under --quiet."""
    def beat():
        while not stop.wait(PROGRESS_EVERY):
            line = progress_line(time.monotonic())
            if line:
                sys.stderr.write(line + "\n")  # one write: never cut by another thread's line
                sys.stderr.flush()
    stop = threading.Event()
    threading.Thread(target=beat, name="progress", daemon=True).start()
    return stop


DEFAULT_REPO = "symfony/symfony"
REPO = DEFAULT_REPO  # overridden by scan.json "repo"
# scan.json "gitlab": {"host": "gitlab.example.org", "forks": true, "delay": 0.5}: `repo` is a project of that GitLab, read
# by gitlab_source.py without a token (README.md, "GitLab"); no such key = GitHub. `forks`: also the pipelines of its
# merge requests that ran in a fork; `delay`: seconds between two requests.
GITLAB = {}
GITLAB_EVENTS = ["merge_request_event", "push", "schedule"]  # scan.json `events` when the key is absent
# Per-repository options, read from scan.json "parser" (all off by default = symfony/symfony behaviour):
#   parsers              log formats to read, from PARSERS (default DEFAULT_PARSERS; see parse_log)
#   <parser name>        {options} of one parser, e.g. "phpunit": {"data_set_in_key": true}
#   data_set_in_key      phpunit: append '@<data set name>' to the test key (maker tests share testExecute)
#   ignore_key_prefixes  phpunit, collision: test classes to ignore, e.g. nested PHPUnit output of a generated app ("App\\")
#   nested_excerpt       phpunit: detail line prefix that wraps a nested PHPUnit run: use the nested error as excerpt
#   ci_errors            turns on the ci_error parser: jobs with no other record use their `##[error]` annotations
#   infra                infra: extra [regex, label] rules
#   real_patterns / flaky_patterns   classify: extra [regex, label] rules, appended to the built-in lists
#   pr_commit_identity / same_commit_rule / single_job_real_commits / single_job_real_jobs   classify (see classify)
#   mass_failure_min_tests   classify: default 5, 0 = off (see classify)
#   recurrence_min_branches  classify: default 4, 0 = off (see classify)
#   drop_flaky_patterns  classify: labels of built-in FLAKY_PATTERNS to drop (too generic for this repo's tests)
#   series_any_job       classify: a series spans jobs (tests sharded across jobs whose split moves)
#   test_paths           candidates: [[class prefix, directory]] to map a test class to its file (default src/<class>.php)
#   component_regex      candidates: regex on the key whose group 1 names the component in candidate file names
#   sig_rules            signatures: extra [regex, replacement] rows, applied before SIG_RULES (random names of this repo)
#   report_root          JUnit reports: regex removed from the start of a test's file path (the runner's checkout)
#   report_max_failures  JUnit reports: failures kept per job, the first ones (default all): a broken change can fail
#                        thousands of tests; keep it above scan.json `broken_run_max_entries`, which leaves such runs out
# The flat phpunit/infra keys are kept for existing scan.json files; a parser sub-block overrides them.
PARSER_OPTIONS = ("parsers", "data_set_in_key", "ignore_key_prefixes", "nested_excerpt", "ci_errors", "infra",
                  "real_patterns", "flaky_patterns", "test_paths", "component_regex",
                  "pr_commit_identity", "same_commit_rule", "single_job_real_commits", "single_job_real_jobs",
                  "series_min_runs", "recurrence_min_hours", "recurrence_min_branches", "maintained_branches_regex",
                  "mass_failure_min_tests", "series_any_job", "drop_flaky_patterns", "sig_rules", "report_root",
                  "report_max_failures")
DEFAULT_MAINTAINED = r"^(main|master|\d+\.(\d+|x))$"  # release / maintained branches (7.4, 1.x, 3.x, main)
CFG = {}
WORKFLOWS = ["unit-tests.yml", "integration-tests.yml", "windows.yml"]
# Manual fields (set with annotate/link/backfill; stored in manual.json and copied into backlog.json by classify).
MANUAL_FIELDS = ("status", "owner", "notes", "classification_override", "fixed_by", "board", "cause", "ruled_on")
MANUAL_DEFAULTS = {"status": "new", "fixed_by": {}}
# ruled_on: the UTC day of a `wontfix`, set by annotate, never typed (wontfix_repeats)
# manual.json (one object per entry id, defaults left out): MANUAL_FIELDS + search links + links_searched (UTC date of
# the last `link` search of the entry: an entry whose search found nothing is not searched again, `link --refresh`
# does) + fix_check.regressed_runs of the commit check (it needs an upstream clone to recompute; open_branches and the
# date fallback's runs are recomputed by every classify) + `suggested`, rule T's result (it needs a clone too; see
# suggestions).
MANUAL_KEYS = MANUAL_FIELDS + ("links", "links_searched")
MANUAL_KEY_DEFAULTS = {**MANUAL_DEFAULTS, "links": [], "links_searched": ""}
# causes.json (committed, per state directory): cause slug -> CAUSE_FIELDS. A flaky entry names its cause in
# manual.json (`annotate --cause`); the Candidates site shows one card per cause (groups.json, `candidates`).
CAUSE_SLUG = re.compile(r"^[a-z0-9-]{1,40}$")
# scan.json "inherit_decisions_from": a sibling state directory of the same repository whose human decisions this one
# takes (pr/ names "symfony": the same test#sig failing in pull-request runs and in push runs is one test to triage).
# An entry with none of DECISION_FIELDS in this directory's manual.json takes INHERIT_FIELDS from the sibling's
# manual.json entry of the same id, when that one has a decision, and is marked `inherited_from`. Inherited fields are
# never written to this directory's manual.json; an annotate that changes one of them makes them all its own.
# The sibling's causes.json is read under this directory's (load_causes), so an inherited cause keeps its card.
DECISION_FIELDS = ("status", "classification_override", "fixed_by", "board", "cause")
INHERIT_FIELDS = DECISION_FIELDS + ("owner", "ruled_on")
# actionable*: the verdict of a CI environment card (`cause --actionable`); actionable_on is set by the command, never typed.
ACTIONABLE_FIELDS = ("actionable", "actionable_by", "actionable_why", "actionable_on")
CAUSE_FIELDS = ("title", "mechanism", "confidence", "evidence", "fix_idea", "board", "ticket", "lead") + ACTIONABLE_FIELDS
# How the author of a mechanism knows it (`cause --confidence`) -> what the fixer's prompt says of it
CONFIDENCE = {"read": "read in the code by its author", "likely": "inferred by its author, not read in the code",
              "guess": "a guess of its author: start from the logs and the code, not from it"}
# Classes fixed in the test code: a state leak takes a flaky entry's path (candidate file, cause card, fixer gate).
TEST_CLASSES = ("flaky", "state-leak")
LINK_CLASSES = TEST_CLASSES + ("unknown",)  # link --classes default: the entries a fixer may take
BOARD_ID = re.compile(r"^[a-z]+-\d+(?:-[a-z0-9]+)*$")  # fix-12, ux-03, mb-01, fix-02-sqlcommon
STATUSES = ("new", "triaged", "reported", "fix-proposed", "fixed", "regressed", "wontfix", "not-flaky")
OPEN_STATUSES = ("new", "triaged", "fix-proposed", "regressed")  # fix-proposed: the reviewer still reads the brief
# kinds whose excerpt is noise (log tails, timings): one signature per key
CONSTANT_SIG_KINDS = ("unattributed", "timeout", "infra", "setup", "breakage")

ANSI = re.compile(r"\x1b\[[0-9;]*m|\[[0-9;]*m")
TS = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ")
NUMBERED = re.compile(r"^(\d+)\) (\S.*)$")
TEST_ID = re.compile(r"^(?P<cls>[A-Za-z_\\][\w\\]+)::(?P<meth>\w+)")
KO = re.compile(r"KO (src[\\/][\w\\/]+)")
TIMEOUT_COMPONENT = re.compile(r"^Timeout (src[\\/][\w\\/]+)")
FATAL = re.compile(r"(?:PHP )?Fatal error: +(.*)")
# CI infrastructure failures (composer downloads): flaky by nature, not a test problem
INFRA_KEYS = [
    (r"is a corrupted zip archive", "INFRA composer: corrupted (0-byte) dist download"),
    (r"(?:Failed to connect to|Could not resolve host:?) \S*packagist|packagist\S* port 443 after \d+ ms: Timeout", "INFRA composer: packagist network timeout"),
    (r"is not a valid zip archive", "INFRA composer: corrupted dist download (not a valid zip archive)"),
    (r"Error \d{3} downloading packages from jsDelivr|returned for \"https://cdn\.jsdelivr\.net", "INFRA importmap: jsDelivr CDN error"),
]
INFRA = re.compile("|".join(f"(?:{p})" for p, _ in INFRA_KEYS))
SECTION = re.compile(r"^(?:There (?:was|were) \d+|\d+ tests? triggered \d+(?: PHPUnit| PHP)?) (failures?|errors?|deprecations?|notices?|risky tests?|warnings?|skipped tests?|skipped test suites?|incomplete tests?):")
IGNORED_SECTIONS = ("skipped test", "skipped test suite", "incomplete test")  # PHPUnit lists them; they are not failures
# sections that list no test failure: the kind of each of their records, read from `section` in failures.jsonl too
SECTION_KINDS = {"deprecation": "deprecation", "notice": "notice"}
DEPRECATION_WORDING = re.compile(r"deprecat|should either be compatible", re.I)
NOTICE_REASON = "PHPUnit or PHP notice: raised by the test's code on every run, not a failure"
# PHPUnit lists these under its risky tests and warnings, but they are remarks on the test's code: kind `notice` too.
# The other messages of these sections can be the failure itself (`This test was aborted after 300 seconds`): kind `test`.
NOTICE_SECTIONS = ("risky", "warning")
NOTICE_WORDING = re.compile(r"#\[Covers\*\] and #\[Uses\*\] attributes do not have an effect when the #\[CoversNothing\]"
                            r"|Test code or tested code did not remove its own (?:error|exception) handlers")
# the data set after the test name, read from the end of TEST_ID; the name may hold quotes, so it runs up to the data
# dump or the end of the line:
#   ` with data set "name" ('arg', …)`, ` with data set #3 (…)`   PHPUnit up to 12.4
#   `@name with data ('arg', …)`, `#3 with data (…)`              PHPUnit 12.5 and later
DATA_SET = re.compile(r' with data set (?:"(?P<old>.*?)"(?= \(|\s*$)|"(?P<cut>(?:[^"\\]|\\.)*)"|#(?P<old_n>\d+))'
                      r'|@(?P<new>\S.*?)(?= with data \(|\s*$)|#(?P<new_n>\d+)(?= with data \(|\s*$)')
DATA_PROVIDER = re.compile(r"The data provider specified for (?P<cls>[\w\\]+)::(?P<meth>\w+) is invalid")
# `php artisan test` (nunomaduro/collision): class state header, failed test line of the listing, failure block header
COLLISION_CLASS = re.compile(r"^\s+(?:PASS|FAIL|WARN|TODO|DEPR|RISK|NOTI|SKIP)\w*\s+([A-Za-z_]\w*\\[\w\\]+)\s*$")
COLLISION_TEST = re.compile(r"^\s+⨯\s+(\S.*?)(?:\s+\d+(?:\.\d+)?s)?\s*$")
COLLISION_BLOCK = re.compile(r"^\s+FAILED\s+(\S.*?)(?:\s{2,}(\w+))?\s*$")
COLLISION_DATA_SET = " with data set"
CI_ERROR = re.compile(r"^##\[error\](.*)")
# CI step failures before/outside the test runner (setup, toolchain): one key per cause, constant signature.
# Classified by the normal rules (usually "real": they hit every job of a commit).
STEP_KEYS = [
    (r"Your requirements could not be resolved to an installable set of packages", "STEP composer: requirements could not be resolved"),
    (r"Playwright does not support (\w+) on (\S+)", "STEP playwright: browser not supported on the runner image"),
    (r"(?:^|: )(\S+): command not found", "STEP shell: command not found"),
]
STEP = re.compile("|".join(f"(?:{p})" for p, _ in STEP_KEYS))
# Playwright list reporter: "  1) [project] › path/to.spec.ts:12:5 › describe › title" (indented, unlike PHPUnit)
# The list reporter may pad a failure header with a "────" rule up to the terminal width: not part of the title.
PW_FAIL = re.compile(r"^ {2}\d+\) \[(?P<proj>[^\]]+)\] › (?P<file>\S+?):\d+:\d+ › (?P<title>.+?)(?:\s+─+)?\s*$")
PW_ERROR = re.compile(r"^\s+(?:Error|\w+Error|\w+Exception)(?: \[[\w-]+\])?: \S")
PW_SUMMARY = re.compile(r"^ {2}\d+ (failed|flaky|interrupted|did not run)$")
PW_SUMMARY_ITEM = re.compile(r"^ {4}\[(?P<proj>[^\]]+)\] › (?P<file>\S+?):\d+:\d+ › (?P<title>.+?)\s*$")
# pnpm recursive run header: "##[group]@symfony/ux-turbo@3.7.0 : test:browser src/Turbo/assets"
PNPM_GROUP = re.compile(r"^(?:##\[group\])?@?[\w./-]+@\S+ : [\w:.-]+ (src/\S+)")
# Vitest: " FAIL  [|project|] test/unit/foo.test.ts > suite > name"
VITEST_FAIL = re.compile(r"^ ?FAIL +(?:\|[^|]+\| )?(?P<file>\S+\.(?:[cm]?[jt]sx?)) > (?P<title>.+?)\s*$")
VITEST_ERROR = re.compile(r"^\s*(?:AssertionError|Error|TypeError|ReferenceError|\w+Error)(?: \[[\w-]+\])?: \S")

# Deterministic classification rules (first match wins). Edit/extend here, then re-run `all`.
# Read in the message only: a test's name may speak of deprecations too (47 of 256 entries owed it to their name alone).
DEPRECATION_RULE = (r"is deprecated|deprecation", "deprecation triggered (usually a dependency release)")
REAL_PATTERNS = [
    (r"cannot extend final class", "dependency made a parent class final"),
    DEPRECATION_RULE,
    (r"Class \"?[\w\\]+\"? not found|Call to undefined method", "API break / missing class"),
]
FLAKY_PATTERNS = [
    (r"Idle timeout reached|timed out|Timeout src|Maximum execution time", "timeout"),
    (r"localhost:\d+|127\.0\.0\.1:\d+|Connection refused|Could not connect|Address already in use", "network/port"),
    # what could not be reached is named: "Could not get class storage for X" is the application's own error
    (r"Could not (?:set up|count|send|get|ack|acknowledge|reject)\b[^.]*\b(?:messages?|transport|queue|stream|response)\b",
     "external service / transport race"),
    (r"filemtime|touch\(|is not fresh", "filesystem timing"),
    # `false is true` says nothing alone: it counts for a test method whose class or name speaks of time or freshness
    (r"^[^@ ]*(?:pause|sleep|elapsed|expir|outdated|lifetime|retryafter|(?<!re)fresh|configcache|(?-i:Ttl|TTL))[^@ ]*(?:@.*)? "
     r".*false is true", "assertion on time or freshness"),
    (r"two arrays are identical|actual size \d+ matches expected size", "ordering / leftover state"),
    # four decimals or more: a measured time. A whole number is left out: it may be a size in memory
    (r"Failed asserting that \d+\.\d{4,} (?:is (?:equal to \S+ or is )?(?:less|greater) than \d|matches expected \d+\.\d{4,})",
     "measured time against a bound"),
]
DEFAULT_INFRA_KEYS, DEFAULT_REAL_PATTERNS, DEFAULT_FLAKY_PATTERNS = tuple(INFRA_KEYS), tuple(REAL_PATTERNS), tuple(FLAKY_PATTERNS)
# Rule D of the suggested verdicts (suggest_d): PHP and SQL engine errors, which a code change makes and a rerun does
# not cure. An assertion message alone matches none; scan.json `suggest_real_patterns` adds [regex, label] rows.
SUGGEST_REAL_PATTERNS = [
    (r"\b(?:Class|Interface|Trait|Enum) \"?[\w\\]+\"? not found", "class, interface, trait or enum not found"),
    (r"Call to undefined (?:function|method)|Undefined (?:class )?constant", "undefined function, method or constant"),
    (r"Unknown named parameter|Too few arguments to (?:function|method)", "unknown named parameter or too few arguments"),
    # PHP's TypeError names the function (`Foo::bar(): `); a JS TypeError does not
    (r"\bTypeError\b.*?\w\(\): |must be of type .+? given", "type error"),
    (r"is not a valid backing value for enum", "invalid enum value"),
    (r"SQLSTATE\[(?:42S02|42S22|42P01|42703)\]|no such (?:table|column)", "missing table or column"),
    (r"\bParseError\b|syntax error, unexpected|SQLSTATE\[42601\]|SQL syntax|near \"[^\"]*\": syntax error",
     "PHP or SQL syntax error"),
]
# Playwright summary statuses: a test listed under "N flaky" failed, then passed on retry.
RETRIED_REASON = "passed on Playwright retry (listed as flaky)"


# ---------------------------------------------------------------- helpers
def on_gitlab():
    return bool(GITLAB)


def passed_ids(ledger, listed):
    """What `passed_on_rerun` looks up, from the runs.jsonl rows and the allruns.jsonl ones (`listed`): the runs that ended
    green after a re-run (GitHub; a run re-run after its failure was read keeps that failure in runs.jsonl, the listing
    knows better), or
    the failed jobs whose last attempt passed (GitLab, `passed_on_retry_job_ids`: one job is retried alone, so the run's
    end says nothing about it: a retried test can pass in a pipeline that failed elsewhere)."""
    if on_gitlab():
        return {j for r in ledger.values() for j in r.get("passed_on_retry_job_ids") or []}
    return {rid for rid, r in ledger.items() if "success" in (r.get("conclusion"), (listed.get(rid) or {}).get("conclusion"))}


def passed_on_rerun(o, passed):
    """Did this occurrence's job pass afterwards on the same commit? `passed`: passed_ids()."""
    return o["job_id" if on_gitlab() else "run_id"] in passed


def p(args, *parts):
    return os.path.join(args.dir, *parts)


def sibling_dir(args):
    """The state directory named by scan.json "inherit_decisions_from" (next to this one), or None."""
    name = (jload(p(args, "scan.json"), {}) or {}).get("inherit_decisions_from") or ""
    if not name:
        return None
    if not re.fullmatch(r"[\w-][\w.-]*", name):
        sys.exit(f"scan.json inherit_decisions_from: {name!r} is not a state directory name")
    return os.path.join(os.path.dirname(os.path.abspath(args.dir)), name)


def has_decision(m):
    """Does a manual.json entry hold a human decision (one of DECISION_FIELDS off its default)?"""
    return any(m.get(f) not in (None, "", {}, MANUAL_DEFAULTS.get(f, "")) for f in DECISION_FIELDS)


def load_causes(args):
    """causes.json of the state dir, over the sibling's (inherit_decisions_from) when it has one."""
    sib = sibling_dir(args)
    base = (jload(os.path.join(sib, "causes.json"), {}) or {}) if sib else {}
    return {**base, **(jload(p(args, "causes.json"), {}) or {})}


def is_ci(e):
    """A CI entry: class `infra` (override included) or kind `fatal`. It joins a CI environment card, fixed outside the
    tests."""
    return (e.get("classification_override") or e["classification"]) == "infra" or e["kind"] == "fatal"


def card_type(e):
    """What a cause holds when this entry joins it: `ci`, `flaky` or `state-leak`; None for an entry no card holds."""
    cls = e.get("classification_override") or e["classification"]
    return "ci" if is_ci(e) else cls if cls in TEST_CLASSES else None


def outp(args, *parts):
    """Derived files (backlog.json, BACKLOG.md, candidates/): git-ignored <dir>/out/, rebuilt from the inputs."""
    return p(args, "out", *parts)


STAMP_INPUTS = ("failures.jsonl", "runs.jsonl", "allruns.jsonl", "scan.json", "manual.json")
LEGACY_DERIVED = ("backlog.json", "BACKLOG.md", "candidates")


def inputs_hash(args):
    """sha1 of the inputs of out/backlog.json and of this script (a code change can change the classification)."""
    import hashlib
    h = hashlib.sha1()
    sib = sibling_dir(args)
    for path in ([p(args, n) for n in STAMP_INPUTS] + ([os.path.join(sib, "manual.json")] if sib else [])
                 + [os.path.abspath(__file__)]):
        h.update(os.path.basename(path).encode() + b"\0")
        if os.path.exists(path):
            with open(path, "rb") as f:
                h.update(f.read())
        h.update(b"\0")
    return h.hexdigest()


def write_stamp(args):
    os.makedirs(outp(args), exist_ok=True)
    with open(outp(args, "STAMP"), "w", encoding="utf-8") as f:
        f.write(inputs_hash(args) + "\n")


def ensure_out(args, keep_inputs=False):
    """Re-classify when out/backlog.json is missing or older than the inputs (STAMP differs).
    keep_inputs: classify without saving manual.json or the STAMP (rebuild-check reads the state dir only).
    args.classified: the caller has just classified this directory that way (`pages`), nothing to check."""
    if getattr(args, "classified", False):
        return
    try:
        with open(outp(args, "STAMP"), encoding="utf-8") as f:
            fresh = f.read().strip() == inputs_hash(args) and os.path.exists(outp(args, "backlog.json"))
    except OSError:
        fresh = False
    if not fresh:
        print("out/ is missing or older than the inputs: running classify first", file=sys.stderr)
        cmd_classify(argparse.Namespace(**{**vars(args), "repo": None, "keep_inputs": keep_inputs}))


UMASK = os.umask(0)
os.umask(UMASK)  # read once, before any thread: jdump gives its temp file the mode open() would


def json_text(data, pad="\n"):
    """json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), byte for byte, some 3 times faster: Python 3.12 indents
    in pure Python. Keys that are not all strings are left to json."""
    if isinstance(data, str):
        return json.encoder.encode_basestring(data)
    if isinstance(data, dict) and data and all(type(k) is str for k in data):
        inner = pad + " "
        return "{" + inner + ("," + inner).join(
            [json.encoder.encode_basestring(k) + ": " + json_text(data[k], inner) for k in sorted(data)]) + pad + "}"
    if isinstance(data, (list, tuple)) and data:
        inner = pad + " "
        return "[" + inner + ("," + inner).join([json_text(x, inner) for x in data]) + pad + "]"
    if type(data) is int:
        return int.__repr__(data)
    return json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False).replace("\n", pad)


def jdump(path, data):
    """Write `path` atomically. The temp file is unique, so parallel writers of one path never share it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        os.chmod(tmp, 0o666 & ~UMASK)
        with open(fd, "w", encoding="utf-8") as f:
            f.write(json_text(data) + "\n")
    except BaseException:
        os.unlink(tmp)
        raise
    os.replace(tmp, path)


def jload(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


_GH_ESCAPE_FLAG = None


def gh_escape_flag():
    """["--allow-escape-sequences"] when this gh knows the flag (newer versions refuse to print job logs with ANSI
    colours without it; older ones, e.g. 2.89 in a cloud container, reject the flag itself), else []."""
    global _GH_ESCAPE_FLAG
    if _GH_ESCAPE_FLAG is None:
        try:
            r = subprocess.run(["gh", "api", "--help"], capture_output=True, text=True)
            _GH_ESCAPE_FLAG = ["--allow-escape-sequences"] if "--allow-escape-sequences" in r.stdout + r.stderr else []
        except OSError:
            _GH_ESCAPE_FLAG = []
    return _GH_ESCAPE_FLAG


class GhRetryable(RuntimeError):
    """A gh call that failed for a reason that passes (rate limit, 5xx) and still failed after the retries: the caller
    must not record its target as done (fetch_runs does not save the run), so the next collect tries it again.
    A plain RuntimeError is permanent (404, 410 Gone: logs expired)."""


_GH_LOCK = threading.Lock()
_gh_calls = {}
GH_MAX_WAIT = 3700  # longest total wait for a primary rate-limit reset in one gh() call, s (a window is one hour)


def gh_resource(argv):
    """The rate-limit resource a `gh api` call counts against: graphql, search or core."""
    if argv[:1] == ("graphql",):
        return "graphql"
    return "search" if any(str(a).startswith("search/") for a in argv) else "core"


def rate_limit(resource):
    """`resources.<resource>` of `gh api rate_limit` ({limit, remaining, reset}); the call costs no quota. It runs gh
    directly, never through gh(), so it is not counted nor retried. None when it fails."""
    try:
        r = subprocess.run(["gh", "api", "rate_limit", "--jq", f".resources.{resource}"], capture_output=True, text=True)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError):
        return None


def throttle(resource, every=100, floor=200):
    """Every `every` gh() calls on `resource` (core or graphql), check its quota and sleep until the reset when fewer
    than `floor` calls are left. gh() also waits for the reset when a call hits the limit: this only keeps the parallel
    calls of collect from running into it together."""
    with _GH_LOCK:
        _gh_calls[resource] = n = _gh_calls.get(resource, 0) + 1
    if n % every:
        return
    q = rate_limit(resource)
    if q and q.get("remaining", floor) < floor:
        wait = max(0, int(q.get("reset", 0)) - int(time.time())) + 5
        print(f"rate limit ({resource}): {q.get('remaining')} left, sleeping {wait}s", file=sys.stderr)
        time.sleep(min(wait, GH_MAX_WAIT))


def gh(*argv, raw=False):
    """`gh api <argv>`: stdout (bytes when raw). A primary rate limit waits for the reset of the call's resource (at most
    GH_MAX_WAIT in all), a secondary one (too many calls at once: refused while the quota has calls left) backs off 60 s, 120 s, ...; 5xx answers back off 10 s, 20 s, ... These failing
    after the retries raise GhRetryable; any other failure RuntimeError (permanent)."""
    # the parser strips the ANSI colours of PHPUnit output
    cmd = ["gh", "api", *gh_escape_flag(), *argv]
    resource = gh_resource(argv)
    if resource != "search":  # `link` paces its search calls itself
        throttle(resource)
    waited, err = 0, ""
    for attempt in range(6):
        r = subprocess.run(cmd, capture_output=True, text=not raw)
        if r.returncode == 0:
            return r.stdout
        err = r.stderr if not raw else r.stderr.decode(errors="replace")
        low = err.lower()
        q = rate_limit(resource) if "rate limit" in low else None
        # refused with calls left: too many at once, whatever the message says. The hour's reset would change nothing
        if "secondary rate limit" in low or "abuse" in low or q and q.get("remaining"):
            print(f"secondary rate limit ({resource}): sleeping {60 * (attempt + 1)}s", file=sys.stderr, flush=True)
            time.sleep(60 * (attempt + 1))
            continue
        if "rate limit" in low:
            wait = max(0, int(q.get("reset", 0)) - int(time.time())) + 5 if q else 60
            if waited + wait > GH_MAX_WAIT:
                break
            print(f"rate limit ({resource}) hit: sleeping {wait}s until the reset", file=sys.stderr)
            time.sleep(wait)
            waited += wait
            continue
        if re.search(r"HTTP 5\d\d|\b50[234]\b", err):
            print(f"GitHub server error ({resource}): trying again in {10 * (attempt + 1)}s", file=sys.stderr, flush=True)
            time.sleep(10 * (attempt + 1))
            continue
        raise RuntimeError(f"{' '.join(cmd)} failed: {err.strip()[:300]}")
    raise GhRetryable(f"{' '.join(cmd)} failed after retries: {err.strip()[:300]}")


def clean(line):
    return ANSI.sub("", TS.sub("", line.rstrip("\r\n")))


SIG_RULES = [
    (re.compile(r"https?://[^\s\"']+"), "<url>"),
    (re.compile(r"\b[A-Za-z]:\\[^\s\"'():]*|(?<![\w\\.])/(?:[\w.\-]+/)+[\w.\-]*"), "<path>"),
    # a relative path on Windows, `src\Foo.php`, as `src/Foo.php`; the extension tells it from a class name
    (re.compile(r"(?<![\w\\/.$:%-])\w[\w.-]*(?:\\[\w.-]+)+\.(?:php|phpt|inc|phar|json|xml|ya?ml|neon|twig|html|txt|js|ts|css"
                r"|lock|dist|ini)\b"), lambda m: m.group(0).replace("\\", "/")),
    (re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"), "<hex>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|sec|seconds?|minutes?)\b"), "<dur>"),
    (re.compile(r":\d{2,5}\b"), ":<port>"),
    (re.compile(r"#\d+"), "#<n>"),
    (re.compile(r"\d+(?:\.\d+)?"), "<n>"),
    (re.compile(r"\s+"), " "),
]


DEFAULT_SIG_RULES = tuple(SIG_RULES)


def normalise(text):
    for rx, sub_ in SIG_RULES:
        text = rx.sub(sub_, text)
    return text.strip()


def test_kind(section, excerpt):
    """Kind of a Class::method record: its section's kind, `notice` for a NOTICE_WORDING remark, else `test`."""
    if section in NOTICE_SECTIONS and NOTICE_WORDING.match(excerpt or ""):
        return "notice"
    return SECTION_KINDS.get(section, "test")


def subject_kind(key, section, excerpt):
    """Kind of a record whose subject is not Class::method: its section's kind, else `test` for a .phpt file, a test
    class (setUpBeforeClass, tearDown) or a PHP warning at file.php:line not worded as a deprecation, else
    `deprecation` (a deprecation source)."""
    if section in SECTION_KINDS:
        return SECTION_KINDS[section]
    if key.endswith(".phpt") or re.fullmatch(r"[\w/]+Test", key) or (
            re.search(r"\.php:\d+$", key) and not DEPRECATION_WORDING.search(excerpt or "")):
        return "test"
    return "deprecation"


def sig_of(kind, excerpt):
    """Error signature: sha1 of the normalised excerpt (constant for noisy kinds)."""
    import hashlib
    basis = kind if kind in CONSTANT_SIG_KINDS else normalise(excerpt or "")
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:8]


def branch_version(b):
    m = re.match(r"^(\d+)\.(\d+)$", b or "")
    if not m and on_gitlab():  # 11.5.x = 11.5, and 11.x comes after every 11.<n>.x
        x = re.match(r"^(\d+)\.(?:(\d+)\.)?x$", b or "")
        if x:
            return int(x.group(1)), int(x.group(2) or 98)
    return (int(m.group(1)), int(m.group(2))) if m else (99, 99)  # 8.x / main: newest


def job_url(run_id, job_id, project=None):
    if on_gitlab():
        return f"https://{GITLAB['host']}/{project or REPO}/-/jobs/{job_id}"
    return f"https://github.com/{REPO}/actions/runs/{run_id}/job/{job_id}"


def load_ledger(args):
    path = p(args, "runs.jsonl")
    if not os.path.exists(path):
        return {}
    return {r["run_id"]: r for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


RUN_FIELDS = ("branch", "workflow", "event", "sha", "date", "base", "project")
# GitLab rows of runs.jsonl only: the parent pipeline, the failed jobs whose last attempt passed, and the pipeline's
# `updatedAt` when it was read (another value now = a retry since: `collect` reads it again).
GITLAB_ROW_FIELDS = ("project", "parent", "passed_on_retry_job_ids", "updated_at")
JOB_FIELDS = ("job_id", "run_id", "job")
FAILURE_HEAD = ("key", "sig", "kind", "section", "component")
UNKNOWN_RUN_VALUES = (None, "", "?")


def in_order(failures):
    """`failures` as every reader wants them: by key and signature, else in the order given (of two failures of one entry in one
    job, the later one gives its excerpt), the jobs of each by run and job; one with no job left goes."""
    out = [(fields, sorted(jobs, key=lambda job: (job["run_id"], job["job_id"]))) for fields, jobs in failures if jobs]
    return sorted(out, key=lambda x: (x[0]["key"], x[0].get("sig") or ""))


def grouped(recs):
    """Records, one per failure and job, as failures: [(fields, [job])], in_order. `fields`: what the failure is (key, sig, kind,
    section, component, excerpt). `job`: JOB_FIELDS and RUN_FIELDS, one dict for all the failures of a job, so that a failure a
    thousand jobs share is one item and a thousand references (969,456 records for 5,229 failures in one directory)."""
    jobs, out = {}, {}
    for r in recs:
        job = {k: r[k] for k in JOB_FIELDS + RUN_FIELDS if k in r}
        fields = {k: v for k, v in r.items() if k not in job}
        job = jobs.setdefault(json.dumps(job, sort_keys=True), job)
        out.setdefault(json.dumps(fields, sort_keys=True), (fields, {}))[1][job["job_id"]] = job
    return in_order((fields, by_id.values()) for fields, by_id in out.values())


def load_grouped(args):
    """failures.jsonl as failures (grouped): a failure line names its jobs, a job line gives the job, its runs.jsonl row the run's
    fields. A line with a key and no "jobs" is a whole record (the layout before 2026-12-14)."""
    path = p(args, "failures.jsonl")
    if not os.path.exists(path):
        return []
    whole, failures, jobs = [], {}, {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            o = json.loads(line)
            o.pop("raw", None)  # the matched log line, stored until 2026-12-03
            if o.get("section") in SECTION_KINDS or o.get("kind") == "deprecation":  # stored before these kinds
                o["kind"] = subject_kind(o["key"], o.get("section"), o.get("excerpt"))
            elif o.get("kind") == "test":
                o["kind"] = test_kind(o.get("section"), o.get("excerpt"))
            if "jobs" in o:
                ids = o.pop("jobs")
                failures.setdefault(json.dumps(o, sort_keys=True), (o, set()))[1].update(ids)
            elif "key" in o:
                whole.append(o)
            elif jobs.setdefault(o["job_id"], o) != o:
                sys.exit(f"{path}: two different lines for job {o['job_id']}")
    ledger, full = load_ledger(args) if failures else {}, {}

    def job_of(jid, fields):
        if jid not in full:
            if jid not in jobs:
                sys.exit(f"{path}: {fields['key']}#{fields['sig']} names job {jid}, which has no job line")
            row = ledger.get(jobs[jid]["run_id"])
            if row is None:
                sys.exit(f"{path}: job {jid} is of run {jobs[jid]['run_id']}, which runs.jsonl does not list "
                         "(the two files go together)")
            full[jid] = {**jobs[jid], **{k: row[k] for k in RUN_FIELDS if k in row and (k != "base" or row[k])}}
        return full[jid]
    return in_order(grouped(whole) + [(fields, [job_of(j, fields) for j in ids]) for fields, ids in failures.values()])


def load_failures(args):
    """failures.jsonl as records, one per failure and job: for the readers that look at few of them."""
    recs = [{**job, **fields} for fields, jobs in load_grouped(args) for job in jobs]
    return sorted(recs, key=lambda r: (r["key"], r.get("sig") or "", r["run_id"], r["job_id"]))


def write_failures(args, failures):
    """Write failures.jsonl from `failures` (grouped): a line per distinct failure (key, sig, kind,
    section, component, excerpt) with the ids of its jobs last, then a line per job. The run fields are left to
    runs.jsonl, written first (write_ledger); a job that knows a run field value runs.jsonl does not hold
    stops the write."""
    path = p(args, "failures.jsonl")
    ledger, lines, out = load_ledger(args), {}, {}
    for job in {id(job): job for _, jobs in failures for job in jobs}.values():
        row = ledger.get(job["run_id"], {})
        for k in RUN_FIELDS:
            if job.get(k) not in UNKNOWN_RUN_VALUES and job[k] != row.get(k):
                sys.exit(f"{path}: job {job['job_id']} has {k} {job[k]!r}, runs.jsonl has {row.get(k)!r} for run "
                         f"{job['run_id']}: not written")
        line = {k: job[k] for k in JOB_FIELDS}
        if lines.setdefault(job["job_id"], line) != line:
            sys.exit(f"{path}: job {job['job_id']} has two runs or two names ({lines[job['job_id']]} and {line}): not written")
    for fields, jobs in failures:
        fields = {**{k: fields[k] for k in FAILURE_HEAD if k in fields}, **{k: fields[k] for k in sorted(fields) if k not in FAILURE_HEAD}}
        out.setdefault(json.dumps(fields, ensure_ascii=False), (fields, set()))[1].update(job["job_id"] for job in jobs)
    with open(path, "w", encoding="utf-8") as f:
        for text, (fields, ids) in sorted(out.items(), key=lambda kv: (kv[1][0]["key"], kv[1][0]["sig"], kv[0])):
            f.write(json.dumps({**fields, "jobs": sorted(ids)}, ensure_ascii=False) + "\n")
        for jid in sorted(lines):
            f.write(json.dumps(lines[jid], ensure_ascii=False) + "\n")


def short_job(name):
    return name.replace("Unit Tests ", "unit ").strip()


def run_url(run_id, project=None):
    """`project`: the fork a GitLab pipeline ran in (the run's `project`), when it is not `repo`."""
    if on_gitlab():
        return f"https://{GITLAB['host']}/{project or REPO}/-/pipelines/{run_id}"
    return f"https://github.com/{REPO}/actions/runs/{run_id}"


def run_branch(r):
    """Branch recorded for a run. A pull_request run's head_branch is the contributor's branch, which can be
    named like a maintained branch (`7.4`) in a fork: record it as `<head owner>:<head_branch>` (the PR head
    label, never matched by `maintained_branches_regex`, unique per fork). Push runs keep head_branch."""
    b = r.get("head_branch", r.get("branch", "")) or ""
    if r.get("event") != "pull_request" or ":" in b:
        return b
    owner = ((r.get("head_repository") or {}).get("owner") or {}).get("login") or r.get("head_owner")
    return f"{owner}:{b}" if owner else b


def pr_list_path(args, label):
    """cache/prs/<sanitized label>-<sha1(label)[:8]>.json"""
    tag = hashlib.sha1(label.encode()).hexdigest()[:8]  # abc:fix/foo and abc:fix_foo sanitize to the same name
    return p(args, "cache", "prs", re.sub(r"[^\w.-]", "_", label) + f"-{tag}.json")


PR_LISTS_BATCH = 40  # head labels per GraphQL query


def pr_lists_graphql(args, labels):
    """Fill cache/prs/ for the `labels` it lacks, PR_LISTS_BATCH of them per GraphQL query instead of one REST call each.
    GraphQL filters on the branch name alone, so the owner is compared here. Left to pr_list, over REST: a label with no
    match, a branch name with over 100 PRs, one with a PR whose fork is gone (no owner to compare), a query that failed."""
    todo = [x for x in labels if ":" in (x or "") and not os.path.exists(pr_list_path(args, x))]
    if len(todo) < 2:
        return
    owner, name = REPO.split("/", 1)

    def ask(batch):
        query = "query($owner: String!, $name: String!, " + ", ".join(f"$h{i}: String!" for i in range(len(batch))) + (
            ") { repository(owner: $owner, name: $name) { ") + " ".join(
            f"p{i}: pullRequests(headRefName: $h{i}, first: 100) {{ pageInfo {{ hasNextPage }} nodes {{ number baseRefName createdAt "
            "headRepositoryOwner { login } } }" for i in range(len(batch))) + " } }"
        argv = ["graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}"]
        for i, label in enumerate(batch):
            argv += ["-f", f"h{i}={label.split(':', 1)[1]}"]
        try:
            return (json.loads(gh(*argv)).get("data") or {}).get("repository") or {}
        except (RuntimeError, ValueError, AttributeError) as e:
            print(f"  ! GraphQL PR lists of {len(batch)} branches failed, REST instead: {scrub(str(e))[:200]}", file=sys.stderr)
            return {}
    batches = [todo[i:i + PR_LISTS_BATCH] for i in range(0, len(todo), PR_LISTS_BATCH)]
    for batch, got in zip(batches, ordered_map(ask, batches, getattr(args, "jobs", 1) or 1)):
        for i, label in enumerate(batch):
            found = got.get(f"p{i}") or {}
            nodes = found.get("nodes") or []
            if (found.get("pageInfo") or {}).get("hasNextPage") or not all((n.get("headRepositoryOwner") or {}).get("login") for n in nodes):
                continue
            mine = [{"number": n["number"], "base": n["baseRefName"], "created_at": n["createdAt"]} for n in nodes
                    if n["headRepositoryOwner"]["login"].lower() == label.split(":", 1)[0].lower()]
            if mine:
                jdump(pr_list_path(args, label), sorted(mine, key=lambda x: x["created_at"]))


def pr_list(args, label):
    """The PRs whose head label is `label` (`owner:branch`), oldest first, via `pulls?head=` (fork PR runs have an
    empty `pull_requests`). Cached in cache/prs/ (pr_list_path), where pr_lists_graphql puts most of them before. None when
    the label has no owner or the call fails."""
    if ":" not in (label or ""):
        return None
    path = pr_list_path(args, label)
    prs = jload(path)
    if prs is None:
        try:
            out = gh("-X", "GET", f"repos/{REPO}/pulls", "-f", "state=all", "-f", f"head={label}",
                     "-f", "per_page=100", "--jq", ".[] | {number, base: .base.ref, created_at} | tojson")
            prs = sorted((json.loads(x) for x in out.splitlines() if x.strip()), key=lambda x: x["created_at"])
        except RuntimeError as e:
            print(f"  ! pr base {label}: {scrub(str(e))[:200]}", file=sys.stderr)
            return None
        jdump(path, prs)
    return prs


def pr_base(prs, created_at=""):
    """Base branch from pr_list(): when the label was reused, the latest PR opened before the run wins. None when
    unknown."""
    before = [x for x in prs or [] if not created_at or x["created_at"] <= created_at] or prs
    return before[-1]["base"] if before else None


def own_head(branch):
    """The run's branch with the `<owner>:` of a PR opened from this repository dropped; a fork's head keeps its owner,
    so its name is never one of this repo's branches."""
    own = REPO.split("/")[0] + ":" if REPO else None
    return branch[len(own):] if own and (branch or "").startswith(own) else branch


def out_of_scope(skip, branch, base=None):
    """scan.json out_of_scope_branches: the PR base is listed, or the run's own branch is (a push, or the head of a
    PR opened from this repository, `<owner>:<branch>`). A fork's head never matches: its name is not this repo's."""
    return (base is not None and base in skip) or own_head(branch) in skip


def skip_run(args, r):
    return out_of_scope(args.skip_branches, run_branch(r), r.get("base"))


def add_bases(args, runs):
    """Set the PR base of every pull_request run of `runs` (a list, returned). Each label is looked up once, many in a
    GraphQL query (pr_lists_graphql), the others alone, `--jobs` at a time (ordered_map)."""
    labels = list(dict.fromkeys(run_branch(r) for r in runs if r.get("event") == "pull_request"))
    pr_lists_graphql(args, labels)
    prs = dict(zip(labels, with_progress_of("PR bases", len(labels), ordered_map(
        lambda label: pr_list(args, label), labels, getattr(args, "jobs", 1) or 1))))
    for r in runs:
        if r.get("event") == "pull_request":
            r["base"] = pr_base(prs[run_branch(r)], r.get("created_at", ""))
    return runs


def save_run(args, r):
    if on_gitlab():  # a run of gitlab_source.run_of
        jdump(p(args, "cache", "runs", f"{r['id']}.json"), {k: r[k] for k in (
            "id", "workflow", "branch", "event", "sha", "created_at", "conclusion", "base") + GITLAB_ROW_FIELDS if r.get(k)})
        return
    extra = {"base": r["base"]} if r.get("base") else {}
    jdump(p(args, "cache", "runs", f"{r['id']}.json"), {
        **extra,
        "id": r["id"],
        "workflow": os.path.basename(r.get("path") or r.get("workflow") or r.get("name", "")),
        "name": r.get("name", ""),
        "branch": run_branch(r),
        "event": r.get("event", ""),
        "sha": (r.get("head_sha") or r.get("sha") or "")[:10],
        "created_at": r.get("created_at", ""),
        "title": (r.get("display_title") or r.get("title") or "")[:120],
        "conclusion": r.get("conclusion", ""),
    })


def log_file(args, job_id):
    """Cached log path: cache/logs/<job>.log.gz (full logs) or <job>.log (older plain copies); None if absent."""
    for ext in (".log.gz", ".log"):
        path = p(args, "cache", "logs", f"{job_id}{ext}")
        if os.path.exists(path):
            return path
    return None


def read_log(args, job_id):
    path = log_file(args, job_id)
    if not path:
        return ""
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def raw_log_lines(args, job_id):
    """The raw lines of a cached log, as read_log(...).splitlines() gives them, read as a stream."""
    path = log_file(args, job_id)
    if not path:
        return
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for raw in f:  # universal newlines, as read(); then splitlines() of each piece = splitlines() of the whole
            yield from raw.splitlines()


def log_lines(args, job_id):
    """The cleaned lines of a cached log, split as parse_log(read_log(...)) splits them, but read as a stream: no copy
    of the whole text, and equal lines share one string (a runaway log of pr/ repeats 833 distinct lines 11 million
    times: 5.5 GB as text and lists, ~0.2 GB this way)."""
    seen, out = {}, []
    for l in raw_log_lines(args, job_id):
        c = clean(l)
        out.append(seen.setdefault(c, c))
    return out


def save_job(args, run_id, job_id, name, content, original_lines=None, full=False, fmt=None):
    """Store a job log (gzip); keep the longest copy if one already exists. full: the content is the whole job log
    (`gh api …/logs` or its signed URL, by collect and resolve), recorded as `"full": true` in the job meta so that
    `resolve` reuses it (full_log_marked). ingest-mcp stores tails: never full. fmt "junit": the content is the job's JUnit
    report, not its log ("" when it has none)."""
    log_path = p(args, "cache", "logs", f"{job_id}.log.gz")
    lines = content.count("\n") + 1
    meta_path = p(args, "cache", "jobs", f"{job_id}.json")
    old = jload(meta_path)
    if old and old.get("log_lines", 0) >= lines:
        if full and old.get("log_lines") == lines and not old.get("full"):
            jdump(meta_path, {**old, "full": True})  # the copy already stored is that full log
        return
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with gzip.open(log_path + ".tmp", "wt", encoding="utf-8") as f:
        f.write(content)
    os.replace(log_path + ".tmp", log_path)
    plain = p(args, "cache", "logs", f"{job_id}.log")
    if os.path.exists(plain):
        os.remove(plain)
    jdump(meta_path, {
        "id": int(job_id), "run_id": int(run_id), "name": name, "log_lines": lines,
        "truncated": bool(original_lines and original_lines > lines),
        "original_lines": original_lines or lines,
        **({"full": True} if full else {}), **({"format": fmt} if fmt else {}),
    })


def full_log_marked(args, job_id):
    """True when the job meta says its cached log is a full download ("full": true). A meta without the marker
    (written before 2026-12-09, or by ingest-mcp) may hold an MCP tail: not trusted, `resolve` downloads the log once
    more and marks it."""
    return bool((jload(p(args, "cache", "jobs", f"{job_id}.json")) or {}).get("full"))


# ---------------------------------------------------------------- collect (gh)
def zip_job_key(name):
    """A job name as it can be matched with its file in a run's log zip: the zip names a job's whole log
    `<n>_<job name>.txt` with `/` written `_` (`Unit Tests - PHP 8.2 6/8` -> `39_Unit Tests - PHP 8.2 6_8.txt`); other
    characters may be changed too, so only letters and digits are compared."""
    return re.sub(r"[^0-9a-z]+", "", name.lower())


def log_text(data):
    """Bytes of a job log as text, the way `gh api …/logs` read with text=True gives it (universal newlines), so a log
    taken from the run zip is stored byte for byte as the per-job download would be."""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def zip_logs(run_id, attempt, jobs):
    """The logs of `jobs` (failed jobs of one run attempt) from that attempt's log zip: one REST call for all of them
    (`runs/<id>/attempts/<n>/logs`) instead of one per job. {job id: text, or the RuntimeError of its fallback}. A job
    whose file is not found once in the zip's root (name changed, truncated or shared), or every job when the zip call
    fails, is fetched alone (`jobs/<id>/logs`), here: the caller's worker never waits on another task."""
    import io
    import zipfile
    files = {}
    try:
        z = zipfile.ZipFile(io.BytesIO(gh(f"repos/{REPO}/actions/runs/{run_id}/attempts/{attempt}/logs", raw=True)))
        root = {}
        for n in z.namelist():
            m = re.fullmatch(r"\d+_(.*)\.txt", n)
            if m:
                root.setdefault(zip_job_key(m.group(1)), []).append(n)
        files = {j["id"]: root[k][0] for j in jobs if len(root.get(k := zip_job_key(j["name"]), [])) == 1}
    except (RuntimeError, zipfile.BadZipFile) as e:
        print(f"  ! run {run_id} attempt {attempt}: log zip not used, job by job: {scrub(str(e))[:200]}", file=sys.stderr)
    out = {}
    for j in jobs:
        if j["id"] in files:
            out[j["id"]] = log_text(z.read(files[j["id"]]))
            continue
        try:
            out[j["id"]] = gh(f"repos/{REPO}/actions/jobs/{j['id']}/logs")
        except RuntimeError as e:
            out[j["id"]] = e
    return out


FAILED_JOBS_GQL = """query($ids: [ID!]!) { nodes(ids: $ids) { ... on WorkflowRun { databaseId checkSuite {
  checkRuns(first: 100, filterBy: {checkType: LATEST, conclusions: [FAILURE]}) { pageInfo { hasNextPage } nodes { databaseId name } }
} } } }"""


def failed_jobs_graphql(runs, batch=50, workers=1):
    """The failed jobs of the latest attempt of `runs` (REST run objects, with their `node_id`), `batch` runs per GraphQL
    query: {run id: [{id, name, conclusion}]}. A check run's databaseId is its job id, its name the job name. This takes
    the job lists off the REST quota (GraphQL has its own). A run missing from the result (no node_id, more than 100
    failed jobs, a query that failed) is listed over REST by the caller."""
    got, ids = {}, [r for r in runs if r.get("node_id")]

    def ask(i):
        argv = ["graphql", "-f", f"query={FAILED_JOBS_GQL}"]
        for r in ids[i:i + batch]:
            argv += ["-f", f"ids[]={r['node_id']}"]
        try:
            return (json.loads(gh(*argv)).get("data") or {}).get("nodes") or []
        except (RuntimeError, ValueError) as e:
            print(f"  ! GraphQL job lists of {len(ids[i:i + batch])} runs failed, REST instead: {scrub(str(e))[:200]}",
                  file=sys.stderr)
            return []
    starts = range(0, len(ids), batch)
    for nodes in with_progress_of("failed job lists", len(starts), ordered_map(ask, starts, workers)):
        for n in nodes:
            cr = ((n or {}).get("checkSuite") or {}).get("checkRuns")
            if not cr or (cr.get("pageInfo") or {}).get("hasNextPage"):
                continue
            got[n["databaseId"]] = [{"id": c["databaseId"], "name": c["name"], "conclusion": "failure"}
                                    for c in cr.get("nodes") or []]
    return got


def progress(args, line):
    path = p(args, "cache", "collect-progress.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + line + "\n")


def week_slices(since, until, days=7):
    """`since..until` cut into windows of at most `days` days (`YYYY-MM-DD..YYYY-MM-DD`), oldest first."""
    import datetime as dt
    day, last = dt.date.fromisoformat(since), dt.date.fromisoformat(until)
    while day <= last:
        end = min(last, day + dt.timedelta(days=days - 1))
        yield f"{day}..{end}"
        day = end + dt.timedelta(days=1)


RUNS_API_LIMIT = 1000  # the most results the runs API returns for one query


RUN_JQ = ("(.workflow_runs[] | select(.status == \"completed\") | {id, node_id, path, name, event, head_branch, head_sha, created_at, "
          "conclusion, run_attempt, display_title, head_owner: .head_repository.owner.login} | tojson)")  # what is read of a run


def list_runs(workflows, events, since, until, jobs=1):
    """{(workflow, event): {run id: run (RUN_JQ)}}: the completed runs created from `since` to `until`, green ones included. The one
    listing of the runs: each reader takes its own out of it.
    A week a query, `jobs` calls at a time: every first page, then the pages its `total_count` announces. A window that reaches
    RUNS_API_LIMIT is read day by day. One whose pages hold fewer distinct runs than the last count announced (a run created meanwhile moves
    the others to later pages) is read again page after page, and so is a day that reaches the limit, which is reported.
    The API is never asked for a status: its `status=` leaves out some finished runs, for good (2026-12-30: 11 of 941 in
    composer/composer, 4 of 243 in a week of cakephp/cakephp, 2 of these failed)."""
    def ask(window, *options, head):
        wf, event, days = window
        text = gh("-X", "GET", f"repos/{REPO}/actions/workflows/{wf}/runs", "-f", f"event={event}", "-f", f"created={days}", "-f",
                  "per_page=100", *options, "--jq", f"{head}, {RUN_JQ}")
        return [x for x in text.split("\n") if x.strip()]  # never splitlines: a title may hold U+2028, which jq prints as it is

    def page(task):
        window, n = task
        first, *lines = ask(window, "-f", f"page={n}", head='"\\(.total_count) \\([.workflow_runs[].id | tostring] | join(" "))"')
        total, *ids = map(int, first.split())  # the ids of unfinished runs too: they are in the count
        return window, total, ids, [json.loads(x) for x in lines]
    out = {(wf, event): {} for wf in workflows for event in events}
    windows = [(wf, event, week) for week in week_slices(since, until) for wf, event in out]
    seen, total = {}, {}

    def read(label, tasks):
        for window, count, ids, runs in with_progress_of(label, len(tasks), ordered_map(page, tasks, jobs)):
            seen.setdefault(window, set()).update(ids)
            total[window] = max(count, total.get(window, 0))
            out[window[:2]].update((r["id"], r) for r in runs)
    read("list runs, first pages", [(w, 1) for w in windows])
    full = [w for w in windows if total[w] >= RUNS_API_LIMIT and w[2][:10] != w[2][12:]]
    days = [(wf, event, day) for wf, event, week in full for day in week_slices(*week.split(".."), 1)]
    read("list runs, first pages of the days", [(w, 1) for w in days])
    windows = [w for w in windows if w not in full] + days
    read("list runs, next pages", [(w, n) for w in windows if total[w] < RUNS_API_LIMIT for n in range(2, (total[w] + 99) // 100 + 1)])
    for w in windows:
        wf, event, (first, last) = w[0], w[1], w[2].split("..")
        if total[w] >= RUNS_API_LIMIT and first != last:  # reached while its pages were read
            out[wf, event].update(list_runs([wf], [event], first, last, jobs)[wf, event])
            continue
        if total[w] >= RUNS_API_LIMIT:
            print(f"  ! {wf} {event} {first}: {total[w]} runs in one day, the runs API's limit is {RUNS_API_LIMIT}: some may be missing", file=sys.stderr)
        if total[w] >= RUNS_API_LIMIT or len(seen[w]) < total[w]:
            out[wf, event].update((r["id"], r) for r in map(json.loads, ask(w, "--paginate", head="empty")))
    return out


def fetch_runs(args, runs, job_lists, done, skip_unlisted):
    """Fetch the failed jobs' logs of `runs` (in this order). `job_lists(r)` gives the [(label, jobs, attempt)] of a run:
    `jobs` is a jobs endpoint, or the jobs already listed (failed_jobs_graphql); `attempt` the run attempt they belong to
    (None: no log zip). Two or more failed logs of one attempt come from its log zip in one call (zip_logs), a single
    one from `jobs/<id>/logs`. Up to args.jobs gh calls at a time (job lists and logs), a few runs ahead; but the results
    are written in run order, logs in job order, and save_run last per run, so an interrupted collect leaves complete
    runs in cache/runs/ and resumes after them. `done(r, got, errors, retry=False)` writes the progress line of a run
    (retry: the run is not saved, the next collect fetches it again). A run with a job list or log that failed for a passing
    reason (GhRetryable: rate limit, 5xx) is not saved, so the next collect tries it again; `skip_unlisted(r)`: neither
    is that run when its jobs could not be listed for any reason."""
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=max(1, args.jobs))

    def jobs_of(path):
        return [json.loads(x) for x in gh(path, "--paginate", "--jq", ".jobs[] | tojson").splitlines() if x.strip()]

    def plan(r):  # in a worker: list the jobs, queue their logs; returns at once (never waits on another task)
        out = []
        for label, src, attempt in job_lists(r):
            try:
                jobs = jobs_of(src) if isinstance(src, str) else src
            except RuntimeError as e:  # e.g. a jobs endpoint answering 502 on every retry: skip it
                out.append((label, e, []))
                continue
            todo = [j for j in jobs if j.get("conclusion") == "failure" and (args.refresh or not log_file(args, j["id"]))]
            if len(todo) >= 2 and attempt:
                fut = pool.submit(zip_logs, r["id"], attempt, todo)
                out.append((label, None, [(j, fut) for j in todo]))
            else:
                out.append((label, None, [(j, pool.submit(gh, f"repos/{REPO}/actions/jobs/{j['id']}/logs")) for j in todo]))
        return out

    window, ahead = [], max(2, 2 * args.jobs)
    logs_got = failed = 0
    st = RunStep("fetch the logs of runs", len(runs)).__enter__()
    try:
        for i, r in enumerate(runs):
            st.done, st.note = i, f"{logs_got} logs, {failed} errors"
            while len(window) <= i + ahead and len(window) < len(runs):
                window.append(pool.submit(plan, runs[len(window)]))
            got, errors, listed_err, retry = 0, 0, False, False
            for label, err, logs in window[i].result():
                if err:
                    listed_err = True
                    retry |= isinstance(err, GhRetryable)
                    print(f"  ! run {r['id']} {label}: jobs not listed, skipped: {scrub(str(err))[:200]}", file=sys.stderr)
                    progress(args, f"error run {r['id']} {label}: {scrub(str(err))[:200]}")
                    errors += 1
                    continue
                for j, fut in logs:
                    try:
                        log = fut.result()
                        if isinstance(log, dict):  # zip_logs: the logs of the whole attempt
                            log = log[j["id"]]
                            if isinstance(log, RuntimeError):
                                raise log
                    except RuntimeError as e:  # logs expired / proxy blocked / quota
                        retry |= isinstance(e, GhRetryable)
                        print(f"  ! job {j['id']}: {scrub(str(e))[:300]}", file=sys.stderr)
                        progress(args, f"error job {j['id']}: {scrub(str(e))[:200]}")
                        errors += 1
                        continue
                    save_job(args, r["id"], j["id"], j["name"], log, full=True)
                    got += 1
            window[i] = None  # free the logs
            logs_got, failed = logs_got + got, failed + errors
            if retry or (listed_err and skip_unlisted(r)):
                if retry:
                    done(r, got, errors, retry=True)
                continue
            save_run(args, r)  # last: marks the run as fetched
            done(r, got, errors)
    finally:
        st.__exit__()
        pool.shutdown(wait=False, cancel_futures=True)


ALLRUN_FIELDS = ("run_id", "workflow", "event", "branch", "sha", "created_at", "conclusion", "run_attempt")
# + "base" (PR base branch) on pull_request rows only


def load_allruns(args):
    path = p(args, "allruns.jsonl")
    if not os.path.exists(path):
        return {}
    return {r["run_id"]: r for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


def with_listing(fields, listed):
    """A run's fields (RUN_FIELDS, of a record or a runs.jsonl row) completed from `listed`, its allruns.jsonl row.
    A value the fields do not know takes the listing's; a pull_request branch stored bare (collected before
    2026-12-02, when run_branch added the head owner) takes the listing's `<owner>:<branch>`, so that runs.jsonl and
    allruns.jsonl name the same workflow/branch pair. Never the other way: a bare listing leaves an owner label."""
    if not listed:
        return fields
    out = dict(fields)
    for k, v in (("branch", listed.get("branch")), ("workflow", listed.get("workflow")),
                 ("event", listed.get("event")), ("sha", listed.get("sha")),
                 ("date", (listed.get("created_at") or "")[:10]), ("base", listed.get("base")),
                 ("project", listed.get("project"))):
        if v and out.get(k) in UNKNOWN_RUN_VALUES:
            out[k] = v
    head = listed.get("branch") or ""
    if (out.get("event") == listed.get("event") == "pull_request" and ":" not in (out.get("branch") or ":")
            and head.split(":", 1)[-1] == out["branch"] and ":" in head):
        out["branch"] = head
    return out


def record_runs(args, runs):
    """`runs` -> their rows of allruns.jsonl (ALLRUN_FIELDS), beside those already there."""
    rows = load_allruns(args)
    for r in runs:
        rows[r["id"]] = {"run_id": r["id"], "workflow": os.path.basename(r["path"]), "event": r["event"], "branch": run_branch(r),
                         "sha": r["head_sha"][:10], "created_at": r["created_at"], "conclusion": r["conclusion"],
                         "run_attempt": r["run_attempt"], **({"base": r["base"]} if r.get("base") else {})}
    with open(p(args, "allruns.jsonl"), "w", encoding="utf-8") as f:
        for rid in sorted(rows):
            f.write(json.dumps(rows[rid], sort_keys=True) + "\n")
    print(f"all-runs: {len(rows)} runs in allruns.jsonl", file=sys.stderr)


# ---- GitLab (scan.json "gitlab"): the listing gives every pipeline with its failed jobs, so one collect reads the failed
# pipelines and the green ones that hide a failed attempt.
_GITLAB = {}  # "client": the one client of this process; (repo, events, forks): (since, runs) already listed


def gitlab_client():
    import gitlab_source
    if "client" not in _GITLAB:
        _GITLAB["client"] = gitlab_source.Client(GITLAB["host"], float(GITLAB.get("delay") or 0.5))
    return _GITLAB["client"]


def gitlab_runs(scan, since, until):
    """The finished pipelines created from `since` to `until`, oldest first (gitlab_source.run_of), `scan.json`
    out_of_scope_branches left out. Listed once per process."""
    import gitlab_source
    events = scan.get("events") or GITLAB_EVENTS
    key = (REPO, tuple(events), bool(GITLAB.get("forks")))
    if key not in _GITLAB or _GITLAB[key][0] > since:
        def step(label, items):
            with RunStep(label) as st:
                for x in items:
                    st.done += 1
                    yield x
        _GITLAB[key] = since, gitlab_source.list_runs(gitlab_client(), REPO, events, since, key[2], step)
    skip = scan.get("out_of_scope_branches") or []
    return [r for _, r in sorted(_GITLAB[key][1].items())
            if since <= r["created_at"][:10] <= until and not out_of_scope(skip, r["branch"], r.get("base"))]


def gitlab_test_jobs(scan, run):
    """The failed test jobs of a pipeline, attempts included: name matched by scan.json `test_jobs` and not by
    `skip_jobs`, and not allowed to fail (a job allowed to fail is watched by nobody, and says nothing of the pipeline)."""
    keep, skip = re.compile(scan.get("test_jobs") or ""), re.compile(scan.get("skip_jobs") or r"(?!)")
    return [j for j in run["failed_jobs"] if keep.search(j["name"]) and not skip.search(j["name"]) and not j["allow_failure"]]


def gitlab_passed(run, jobs):
    """The ids of `jobs` (failed attempts) whose last attempt passed. A job name with no failed last attempt may still
    have been canceled or be running: the pipeline's successful jobs are read to tell."""
    open_ = {j["name"] for j in jobs} - {j["name"] for j in jobs if not j["retried"]}
    if not open_:
        return []
    ok = {j["name"] for j in gitlab_client().jobs(run.get("project") or REPO, run["id"], "SUCCESS") if not j["retried"]}
    return sorted(j["id"] for j in jobs if j["name"] in open_ & ok)


def collect_gitlab(args):
    """Every finished pipeline of the window with a failed test job: the job's JUnit report -> cache/, save_run last. A
    pipeline is read when it is new, or when its `updated_at` changed since (a job retried later); a job already in
    runs.jsonl or in cache/ is not downloaded again. A pipeline with a call that failed for a passing reason is not
    saved, so the next collect tries it again. A refusal stops the scan."""
    from concurrent.futures import ThreadPoolExecutor

    import gitlab_source
    scan, ledger = jload(p(args, "scan.json"), {}) or {}, load_ledger(args)
    runs = [r for r in gitlab_runs(scan, args.since, args.until)
            if not args.branches or r["branch"] in args.branches or r.get("base") in args.branches]
    todo = []
    for r in runs:
        jobs = gitlab_test_jobs(scan, r)
        seen = jload(p(args, "cache", "runs", f"{r['id']}.json")) or ledger.get(r["id"]) or {}
        if jobs and (args.force or args.refresh or seen.get("updated_at") != r["updated_at"]):
            todo.append((r, jobs))
    print(f"{len(runs)} finished pipelines in {args.since}..{args.until}, {len(todo)} to read", file=sys.stderr)

    def job(r, j):
        known = (ledger.get(r["id"]) or {}).get("failed_job_ids") or []
        if not args.refresh and (log_file(args, j["id"]) or j["id"] in known and not args.force):
            return False
        save_job(args, r["id"], j["id"], j["name"], gitlab_client().report(j["report"]) if j["report"] else "", full=True,
                 fmt="junit")
        return True

    pool, got_all, failed = ThreadPoolExecutor(max_workers=max(1, args.jobs)), 0, 0
    try:
        with RunStep("fetch the reports of pipelines", len(todo)) as st:
            ahead, window = 2 * max(1, args.jobs), []
            for i, (r, jobs) in enumerate(todo):
                st.done, st.note = i, f"{got_all} reports, {failed} errors"
                while len(window) <= i + ahead and len(window) < len(todo):
                    r_, jobs_ = todo[len(window)]
                    window.append((pool.submit(gitlab_passed, r_, jobs_), [(j, pool.submit(job, r_, j)) for j in jobs_]))
                passed, reports = window[i]
                got, errors, retry = 0, 0, False
                for what, fut in [(f"run {r['id']}", passed)] + [(f"job {j['id']}", f) for j, f in reports]:
                    try:
                        res = fut.result()
                        got += res is True
                    except gitlab_source.Refused as e:
                        progress(args, f"error {what}: {scrub(str(e))[:200]}")
                        raise
                    except RuntimeError as e:
                        retry |= isinstance(e, gitlab_source.Retryable) or fut is passed
                        print(f"  ! {what}: {scrub(str(e))[:300]}", file=sys.stderr)
                        progress(args, f"error {what}: {scrub(str(e))[:200]}")
                        errors += 1
                window[i] = None
                got_all, failed = got_all + got, failed + errors
                if not retry:
                    save_run(args, {**r, "passed_on_retry_job_ids": passed.result()})
                progress(args, f"{r['created_at'][:10]} {r['workflow']} {r['branch']} run {r['id']}: {got} reports, "
                               f"{errors} errors" + (", retry later" if retry else ""))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    print(f"{len(todo)} pipelines read, {got_all} reports, {failed} errors", file=sys.stderr)


def collect_all_gitlab(args):
    """record_runs for a GitLab source. `run_attempt` 2: a green pipeline with a failed attempt of a test job."""
    scan, rows = jload(p(args, "scan.json"), {}) or {}, load_allruns(args)
    for r in gitlab_runs(scan, args.since, args.until):
        rows[r["id"]] = {"run_id": r["id"], **{k: r[k] for k in ("workflow", "event", "branch", "sha", "created_at", "conclusion")},
                         "run_attempt": 2 if r["conclusion"] == "success" and gitlab_test_jobs(scan, r) else 1,
                         **{k: r[k] for k in ("base", "project") if r.get(k)}}
    with open(p(args, "allruns.jsonl"), "w", encoding="utf-8") as f:
        for rid in sorted(rows):
            f.write(json.dumps(rows[rid], sort_keys=True) + "\n")
    print(f"all-runs: {len(rows)} runs in allruns.jsonl", file=sys.stderr)


def collect_parts(args):
    """What this collect reads: `failed`, the failed runs; `all`, every run, for allruns.jsonl; `reruns`, the runs green after a
    re-run, whose earlier attempts failed. `scan` asks for the three, the command line for one."""
    return getattr(args, "parts", None) or ({"all"} if args.all_runs else {"reruns"} if args.reruns else {"failed"})


def cmd_collect(args):
    """One listing of the window (list_runs), then what collect_parts names: allruns.jsonl, and in cache/ the logs of the failed jobs of
    the runs not read yet (neither in runs.jsonl nor in cache/runs/, which an interrupted collect leaves: parse adds them).
    A run that passed only after a re-run gives the failed jobs of its earlier attempts; its runs.jsonl row keeps the
    conclusion "success" = passed on re-run, same commit."""
    parts = collect_parts(args)
    if on_gitlab():
        if "failed" in parts:
            collect_gitlab(args)
        if "all" in parts:
            collect_all_gitlab(args)
        if parts == {"reruns"}:
            print("collect --reruns: nothing to do on GitLab, `collect` reads the retried jobs too", file=sys.stderr)
        return
    ledger, listing = load_ledger(args), list_runs(args.workflows, args.events, args.since, args.until, args.jobs)
    failed = lambda r: r["conclusion"] == "failure"
    wanted = lambda r: "failed" in parts if failed(r) else "reruns" in parts and r["conclusion"] == "success" and r["run_attempt"] > 1
    runs = [r for found in listing.values() for r in found.values() if "all" in parts or wanted(r)]
    runs = [r for r in add_bases(args, runs) if not skip_run(args, r)]
    if "all" in parts:
        record_runs(args, runs)
    runs = [r for r in runs if wanted(r) and (not args.branches or r["head_branch"] in args.branches)]
    for wf, event in listing:
        mine = [failed(r) for r in runs if r["id"] in listing[wf, event]]
        print(f"{wf} {event}: {sum(mine)} failed runs, {len(mine) - sum(mine)} green after a re-run in {args.since}..{args.until}", file=sys.stderr)
    todo = [r for r in sorted(runs, key=lambda r: r["id"]) if (args.force or r["id"] not in ledger)
            and ((args.refresh if failed(r) else args.force) or not os.path.exists(p(args, "cache", "runs", f"{r['id']}.json")))]
    listed = failed_jobs_graphql([r for r in todo if failed(r)], workers=args.jobs)
    of = lambda r: f"repos/{REPO}/actions/runs/{r['id']}"

    def job_lists(r):
        if failed(r):
            return [("latest attempt", listed[r["id"]] if r["id"] in listed else f"{of(r)}/jobs?filter=latest&per_page=100", r["run_attempt"])]
        return [(f"attempt {a}", f"{of(r)}/attempts/{a}/jobs?per_page=100", a) for a in range(1, r["run_attempt"])]

    def done(r, got, errors, retry=False):
        what = f"run {r['id']}" if failed(r) else f"rerun {r['id']} (attempt {r['run_attempt']})"
        progress(args, f"{r['created_at'][:10]} {os.path.basename(r['path'])} {run_branch(r)} {what}: "
                       f"{got} logs, {errors} errors" + (", retry later" if retry else ""))
    fetch_runs(args, todo, job_lists, done, skip_unlisted=failed)


# ---------------------------------------------------------------- ingest (MCP dumps)
def cmd_ingest_mcp(args):
    """Accept raw JSON returned by GitHub MCP `actions_list list_workflow_runs`
    and `get_job_logs failed_only=true return_content=true` (as saved to files).
    Runs already in runs.jsonl are skipped unless --force."""
    files = sorted({f for pat in args.files for f in glob.glob(pat)})
    ledger = load_ledger(args)
    listed, new_runs, njobs, skipped = set(), set(), 0, set()
    for f in files:
        try:
            d = jload(f)
        except (json.JSONDecodeError, UnicodeDecodeError):
            print(f"skip (not JSON): {f}", file=sys.stderr)
            continue
        if isinstance(d, dict) and "workflow_runs" in d:
            for r in d["workflow_runs"]:
                if r.get("conclusion") == "failure":
                    if r["id"] in ledger and not args.force:
                        skipped.add(r["id"])
                        continue
                    save_run(args, r)
                    listed.add(r["id"])
        elif isinstance(d, dict) and "logs" in d and "run_id" in d:
            if int(d["run_id"]) in ledger and not args.force:
                skipped.add(int(d["run_id"]))
                continue
            for j in d["logs"]:
                c = j.get("logs_content") or ""
                if c:
                    save_job(args, d["run_id"], j["job_id"], j["job_name"], c, j.get("original_length"))
                    new_runs.add(int(d["run_id"]))
                    njobs += 1
        elif isinstance(d, dict) and "job_id" in d and "logs_content" in d:  # single-job call
            if (args.run_id or 0) in ledger and not args.force:
                skipped.add(args.run_id)
                continue
            save_job(args, args.run_id or 0, d["job_id"], d.get("job_name", ""), d["logs_content"],
                     d.get("original_length"))
            new_runs.add(args.run_id or 0)
            njobs += 1
    print(f"ingested {len(new_runs)} new runs ({njobs} job logs), {len(listed)} failed runs listed; "
          f"skipped {len(skipped)} runs already in runs.jsonl; {len(files)} files", file=sys.stderr)


# ---------------------------------------------------------------- parse
# ---- one parser per log format. Each reads the whole log with its own state and returns
# (line index, record) pairs; parse_log() merges them in order of appearance (see merge_records).
def track_components(lines):
    """Component in effect at each line: PHPUnit `Testing src/…` / `Configuration: …/src/X/phpunit…`,
    or a pnpm recursive-run header `##[group]@pkg@ver : script src/X/assets`."""
    comps, component, quiet = [], None, set()  # quiet: lines that set no component (most lines; memoized)
    for line in lines:
        if line in quiet:
            comps.append(component)
            continue
        m = re.match(r"^Testing (src[\\/]\S+)", line) or re.search(r"Configuration: .*?(src[\\/][\w\\/]+?)[\\/]phpunit", line)
        if m:
            component = m.group(1).replace("\\", "/")
        m2 = PNPM_GROUP.match(line)
        if m2:
            component = m2.group(1).rstrip("/")
        if not m and not m2:
            quiet.add(line)
        comps.append(component)
    return comps


def parse_phpunit(lines, comps, opts):
    """PHPUnit result sections, fatals, `An error occurred inside PHPUnit.`, simple-phpunit `Timeout src/…`."""
    out, section = [], None
    quiet = set()  # lines that match none of the patterns below: nothing to do whatever the state (memoized)
    for i, line in enumerate(lines):
        if line in quiet:
            continue
        component = comps[i]
        if PNPM_GROUP.match(line):
            continue
        s = SECTION.match(line)
        if s:
            section = re.sub(r"s$", "", s.group(1)).replace("risky test", "risky")
            continue
        m = numbered = NUMBERED.match(line)
        if m and section:
            if section in IGNORED_SECTIONS:
                continue
            subject = m.group(2).strip()
            detail = next((x.strip() for x in lines[i + 1:i + 4] if x.strip()), "")
            t = TEST_ID.match(subject)
            dp = None if t else DATA_PROVIDER.match(detail)
            if dp:  # "1) Error" + "The data provider specified for X::m is invalid." + the cause
                t, detail = dp, next((x.strip() for x in lines[i + 2:i + 5] if x.strip()), detail)
            if t and any(t["cls"].startswith(px) for px in opts.get("ignore_key_prefixes", [])):
                continue
            if opts.get("nested_excerpt") and detail.startswith(opts["nested_excerpt"]):
                detail = nested_error(lines, i + 1) or detail
            if HTTP_STATUS.match(detail):
                detail = f"{detail} {last_request_exception(lines, i + 1)}".strip()
            if COMMAND_FAILED.match(detail):
                detail = failed_command(lines, i + 1, detail)
            if t:
                key = f"{t['cls']}::{t['meth']}"
                ds = DATA_SET.match(subject, t.end()) if opts.get("data_set_in_key") and not dp else None
                if ds:
                    key += "@" + next(g for g in ds.groups() if g is not None)
                kind = test_kind(section, detail)
            else:  # e.g. "1) /path/vendor/x.php:96" deprecation sources, a .phpt file, a test class
                key = re.sub(r"^.*?/vendor/", "vendor/", subject.replace("\\", "/"))
                key = re.sub(r"^.*?/src/Symfony/", "src/Symfony/", key)
                kind = subject_kind(key, section, detail[:200])
            out.append((i, {"key": key, "kind": kind, "section": section,
                            "excerpt": detail[:200], "component": component}))
            continue
        m = FATAL.search(line) if "Fatal error:" in line else None  # the regex needs it; `in` costs far less than the search
        if m and not line.startswith("PHP Fatal"):
            msg = re.sub(r" in [A-Z]:\\\S+| in /\S+", "", m.group(1)).strip()
            src = re.search(r"src[\\/]Symfony[\\/][\w\\/]+\.php", m.group(1))
            key = "FATAL " + (src.group(0).replace("\\", "/") if src else msg[:80])
            out.append((i, {"key": key, "kind": "fatal", "section": "fatal",
                            "excerpt": msg[:200], "component": component}))
            continue
        phpunit_error = line.strip() == "An error occurred inside PHPUnit."
        m = None if phpunit_error else TIMEOUT_COMPONENT.match(line)
        # an INFRA line is owned by parse_infra; searched only here, where it would become a record, as INFRA is costly
        if (phpunit_error or m) and INFRA.search(line):
            continue
        if phpunit_error:
            msg = next((x.strip() for x in lines[i + 1:i + 4] if x.startswith("Message:")), "Message: ?")
            obj = next((re.search(r"Object\(([\w\\]+Test)\)", x) for x in lines[i + 1:i + 40]
                        if re.search(r"Object\(([\w\\]+Test)\)", x)), None)
            meth = next((re.search(r"build(?:DataProviderTestSuite)?\(.*?'(test\w*)", x) for x in lines[i + 1:i + 40]
                         if re.search(r"build(?:DataProviderTestSuite)?\(.*?'(test\w*)", x)), None)
            key = "PHPUNIT-ERROR " + (obj.group(1) if obj else "?") + (f"::{meth.group(1)}" if meth else "")
            out.append((i, {"key": key, "kind": "phpunit-error", "section": "phpunit-error",
                            "excerpt": msg[:200], "component": component}))
            continue
        if m:
            comp = m.group(1).replace("\\", "/")
            out.append((i, {"key": f"TIMEOUT {comp}", "kind": "timeout", "section": "timeout",
                            "excerpt": line[:200], "component": comp}))
        elif not numbered:  # a numbered line may count once a section starts: never quiet
            quiet.add(line)
    return out


def collision_method(desc):
    """Method name behind a Collision test description, and whether the description was cut by the terminal width.
    Collision drops a leading `test`, puts a space before each capital and lower-cases the rest; a data set follows
    as ` with data set …`. A cut name ends with `…` and keeps it: `testShouldRefuseAnOrderWith…`."""
    cut = desc.find(COLLISION_DATA_SET)
    truncated = False
    if cut >= 0:
        desc = desc[:cut]
    elif desc.endswith("…"):
        desc = desc[:-1]
        n = next((n for n in range(len(COLLISION_DATA_SET), 1, -1) if desc.endswith(COLLISION_DATA_SET[:n])), 0)
        desc = desc[:len(desc) - n] if n else desc
        truncated = n < len(" with d")  # a shorter tail (" with") may also be the method's own words
    meth = "test" + "".join(w[:1].upper() + w[1:] for w in desc.split())
    return meth + ("…" if truncated else "")


def parse_collision(lines, comps, opts):
    """`php artisan test` output. The listing names every failed test in full (`⨯ <description>` under
    `FAIL <class>`); the `FAILED` blocks printed after it, in the same order, carry the message but cut
    `<class> > <description>` to the terminal width. Each block is paired with the next listed test it can name."""
    listed, blocks, cls = [], [], None
    for i, line in enumerate(lines):
        m = COLLISION_CLASS.match(line)
        if m:
            cls = m.group(1)
            continue
        m = COLLISION_TEST.match(line)
        if m and cls:
            listed.append((cls, m.group(1)))
            continue
        m = COLLISION_BLOCK.match(line)
        if m:
            blocks.append((i, m.group(1), m.group(2)))
    out, k = [], 0
    for i, subject, exc in blocks:
        head = subject.rstrip("…").rstrip()

        def names(test):  # both sides may be cut: compare what the two have in common
            full = f"{test[0]} > {test[1]}".rstrip("…").rstrip()
            n = min(len(full), len(head))
            return full[:n] == head[:n]
        j = next((j for j in range(k, len(listed)) if names(listed[j])), None)
        if j is None:
            continue
        (cls, desc), k = listed[j], j + 1
        if any(cls.startswith(px) for px in opts.get("ignore_key_prefixes", [])):
            continue
        detail = next((x.strip() for x in lines[i + 1:i + 4] if x.strip()), "")
        if HTTP_STATUS.match(detail):
            detail = f"{detail} {last_request_exception(lines, i + 1)}".strip()
        elif exc:  # PHPUnit prints the exception class before the message; Collision only has its short name
            detail = f"{exc}: {detail}"
        out.append((i, {"key": f"{cls}::{collision_method(desc)}", "kind": "test",
                        "section": "error" if exc else "failure", "excerpt": detail[:200], "component": comps[i]}))
    return out


def parse_playwright(lines, comps, opts):
    """Playwright list reporter. A test listed under `N flaky` in the summary passed on retry: kind `retried`."""
    out, status, summary = [], {}, None
    for i, line in enumerate(lines):
        if PNPM_GROUP.match(line):
            summary = None
            continue
        m = PW_FAIL.match(line)
        if m:
            key = js_test_key(comps[i], m["file"], m["title"])
            detail = next((x.strip() for x in lines[i + 1:i + 12] if PW_ERROR.match(x)), "")
            if not any(r["key"] == key for _, r in out):
                out.append((i, {"key": key, "kind": "test", "section": "playwright",
                                "excerpt": detail[:200], "component": comps[i]}))
            continue
        m = PW_SUMMARY.match(line)
        if m:
            summary = m.group(1)
            continue
        if summary:
            m = PW_SUMMARY_ITEM.match(line)
            if m:
                status[js_test_key(comps[i], m["file"], m["title"])] = summary
                continue
            summary = None
    for _, r in out:
        if status.get(r["key"]) == "flaky":
            r["kind"] = "retried"
    return out


def parse_vitest(lines, comps, opts):
    out = []
    for i, line in enumerate(lines):
        m = VITEST_FAIL.match(line)
        if m:
            key = js_test_key(comps[i], m["file"], m["title"])
            detail = next((x.strip() for x in lines[i + 1:i + 12] if VITEST_ERROR.match(x)), "")
            if not any(r["key"] == key for _, r in out):
                out.append((i, {"key": key, "kind": "test", "section": "vitest",
                                "excerpt": detail[:200], "component": comps[i]}))
    return out


def parse_step(lines, comps, opts):
    """CI step failures outside a test runner (STEP_KEYS): kind `setup`."""
    out = []
    for i, line in enumerate(lines):
        if STEP.search(line):
            key = next(k for pat, k in STEP_KEYS if re.search(pat, line))
            if not any(r["key"] == key for _, r in out):
                out.append((i, {"key": key, "kind": "setup", "section": "setup",
                                "excerpt": scrub(line.strip())[:200], "component": comps[i]}))
    return out


def parse_failed_step(lines, comps, opts):
    """The CI step a job died in, matched against scan.json `failed_step.rules`: [step command prefix, message
    regex or "", kind, key label], first match wins. Kind `setup` (key `STEP <label>`) is the branch's own code,
    kind `infra` (key `INFRA <label>`) the CI environment."""
    rules = opts.get("rules") or []
    end = next((i for i, l in enumerate(lines) if "##[error]Process completed with exit code" in l),
               next((i for i, l in enumerate(lines) if l.startswith("##[error]")), None))
    if end is None or not rules:
        return []
    start = next((i for i in range(end, -1, -1) if lines[i].startswith("##[group]Run ")), None)
    cmd = lines[start][len("##[group]Run "):].strip() if start is not None else ""
    body = lines[next((i for i in range(start or 0, end) if lines[i].startswith("##[endgroup]")), start or 0) + 1:end + 1]
    for prefix, pattern, kind, label in rules:
        if kind not in ("setup", "infra"):
            raise SystemExit(f"scan.json parser: failed_step rule kind {kind!r} (setup or infra)")
        hit = next((l for l in body if re.search(pattern, l)), None) if pattern else None
        if cmd.startswith(prefix) and (hit or not pattern):
            break
    else:
        return []
    fatal = next((m.group(0) for m in map(FATAL.search, body) if m), None)
    box = next((i for i, l in enumerate(body) if re.match(r"In \S+ line \d+:$", l.strip())), None)
    if hit or fatal:
        excerpt = hit or fatal
    elif box is not None:  # artisan prints the exception in a box, hard-wrapped mid-word
        msg = []
        for l in body[box + 1:]:
            if l.strip():
                msg.append(l.strip())
            elif msg:
                break
        excerpt = f"{body[box].strip()} {''.join(msg)}"
    else:
        excerpt = next((l for l in body if re.search(r"\berror\b", l, re.I)), " | ".join(l.strip() for l in body if l.strip()))
    return [(end, {"key": f"{'INFRA' if kind == 'infra' else 'STEP'} {label or prefix}", "kind": kind, "section": kind,
                   "excerpt": scrub(excerpt.replace("##[error]", "").strip())[:200], "component": comps[end]})]


def parse_infra(lines, comps, opts):
    """CI infrastructure (INFRA_KEYS + scan.json infra): kind `infra`, one record per key."""
    out, quiet = [], set()
    for i, line in enumerate(lines):
        if line in quiet:
            continue
        if not INFRA.search(line) or SECTION.match(line):
            quiet.add(line)
            continue
        key = next(k for pat, k in INFRA_KEYS if re.search(pat, line))
        if not any(r["key"] == key for _, r in out):
            out.append((i, {"key": key, "kind": "infra", "section": "infra",
                            "excerpt": scrub(line.strip())[:200], "component": comps[i]}))
    return out


def parse_ci_error(lines, comps, opts):
    """Fallback for jobs with no other record: their `##[error]` annotations (PHPStan, setup steps)."""
    out = []
    for i, line in enumerate(lines):
        m = CI_ERROR.match(line)
        if m and not m.group(1).startswith("Process completed with exit code"):
            msg = re.sub(r"\s+", " ", m.group(1)).strip()
            if not any(r["excerpt"] == msg[:200] for _, r in out):
                out.append((i, {"key": "CI-ERROR " + msg[:100], "kind": "ci-error", "section": "ci-error",
                                "excerpt": msg[:200], "component": comps[-1] if comps else None}))
    return out


# name -> (function, its options in scan.json "parser"). Order breaks ties between records of one line.
PARSERS = {
    "phpunit": (parse_phpunit, ("data_set_in_key", "ignore_key_prefixes", "nested_excerpt")),
    "collision": (parse_collision, ("ignore_key_prefixes",)),
    "playwright": (parse_playwright, ()),
    "vitest": (parse_vitest, ()),
    "step": (parse_step, ()),
    "failed_step": (parse_failed_step, ("rules",)),
    "infra": (parse_infra, ("infra",)),
    "ci_error": (parse_ci_error, ()),
}
DEFAULT_PARSERS = ("phpunit", "infra")  # "ci_error" is also on when the legacy `ci_errors` is true


def enabled_parsers():
    names = CFG.get("parsers") or list(DEFAULT_PARSERS) + (["ci_error"] if CFG.get("ci_errors") else [])
    return [n for n in PARSERS if n in names]


def parser_opts(name):
    """Options of one parser: legacy flat keys of the "parser" block, overridden by its own sub-block."""
    flat = {k: CFG[k] for k in PARSERS[name][1] if k in CFG and not isinstance(CFG[k], dict)}
    sub = CFG.get(name)
    return {**flat, **(sub if isinstance(sub, dict) else {})}


def merge_records(pairs):
    """One job's records, ranked: test-level records explain the job; else a setup step; else infra.
    `ci-error` records only come from the fallback parser, run when nothing else was found."""
    found = [r for _, _, r in sorted(pairs, key=lambda x: (x[0], x[1]))]
    if any(f["kind"] not in ("infra", "setup") for f in found):  # packagist warnings also appear in jobs that fail for other reasons
        return [f for f in found if f["kind"] not in ("infra", "setup")]
    if any(f["kind"] == "setup" for f in found):  # a step failure explains the job; a download warning doesn't
        return [f for f in found if f["kind"] == "setup"]
    return found


def parse_log(text):
    """Return list of failure dicts found in one job log (order of appearance), and its cleaned lines."""
    return parse_lines([clean(l) for l in text.splitlines()])


def parse_lines(lines):
    """parse_log on lines already cleaned (log_lines reads them from the cache as a stream)."""
    comps = track_components(lines)
    names = enabled_parsers()
    pairs = []
    for rank, name in enumerate(n for n in names if n != "ci_error"):
        pairs += [(i, rank, r) for i, r in PARSERS[name][0](lines, comps, parser_opts(name))]
    found = merge_records(pairs)
    if not found and "ci_error" in names:
        found = [r for _, r in parse_ci_error(lines, comps, parser_opts("ci_error"))]
    return found, lines


HTTP_STATUS = re.compile(r"Expected response status code \[\d+\] but received \d+\.")


def last_request_exception(lines, start, limit=12):
    """Laravel prints the exception behind an unexpected HTTP status after the assertion; without it every 500
    shares one signature. Returns its first line without the file path, or "" when absent."""
    for k in range(start, min(len(lines), start + limit)):
        if k > start and (NUMBERED.match(lines[k]) or SECTION.match(lines[k])):
            return ""
        if lines[k].strip() == "The following exception occurred during the last request:":
            msg = next((x.strip() for x in lines[k + 1:k + 4] if x.strip()), "")
            return re.sub(r" in /\S+$", "", msg)
    return ""


COMMAND_FAILED = re.compile(r"(?:[\w\\]+\\)?ProcessFailedException: The command .*failed\.$")
COMMAND_EXIT = re.compile(r"^Exit Code: \d+ ?\((.+)\)$")
COMMAND_ERROR = re.compile(r"(?:PHP )?(?:Fatal|Parse) error: |\bUncaught \S|^(?:[\w\\]+\\)?\w*(?:Exception|Error)(?: \[[\w-]+\])?: \S"
                           r"|^(?:ERROR|Error): \S|^Could not open input file")


def failed_command(lines, start, detail, limit=600):
    """`detail` (Symfony Process: `ProcessFailedException: The command "…" failed.`) with what the command said first:
    its first error line, after the meaning of its exit code unless that is `General error`. Every failure of one
    command shares one signature without it. The command comes last, where a cut excerpt loses it."""
    code, error, dump = "", "", False
    for k in range(start, min(len(lines), start + limit)):
        if k > start and (NUMBERED.match(lines[k]) or SECTION.match(lines[k])):
            break
        m = None if dump else COMMAND_EXIT.match(lines[k].strip())
        if m:
            code, dump = "" if m.group(1) == "General error" else m.group(1), True
        elif dump and COMMAND_ERROR.search(lines[k].strip()):
            error = re.sub(r" in (?:/|[A-Za-z]:\\).*$", "", lines[k].strip())
            break
    said = ": ".join(x for x in (code, error) if x)
    name, _, command = detail.partition(": ")
    return f"{name.split(chr(92))[-1]}: {said} - {command}" if said else detail


def nested_error(lines, start, limit=600):
    """First error of a nested PHPUnit run printed inside a failure detail (MakerBundle runs the
    generated app's tests): the line after its first numbered entry, prefixed with `nested:`."""
    nested = False
    for k in range(start, min(len(lines), start + limit)):
        if SECTION.match(lines[k]):
            nested = not SECTION.match(lines[k]).group(1).startswith(("skipped", "incomplete"))
            continue
        if nested and NUMBERED.match(lines[k]):
            msg = next((x.strip() for x in lines[k + 1:k + 4] if x.strip()), "")
            return f"nested: {NUMBERED.match(lines[k]).group(2).strip()[:60]}: {msg}" if msg else None
        if k > start and NUMBERED.match(lines[k]) and not nested:
            return None  # next outer failure
    return None


def js_test_key(component, file, title):
    """Stable key for a JS test: package-relative file (without line:col) + describe/title path."""
    file = file.replace("\\", "/")
    if component and not file.startswith("src/"):
        file = f"{component}/{file}"
    return f"{file} › {title.strip()}"


def resolve_cut_names(args, recs, old):
    """A test name cut by the terminal width (ends with `…`, see collision_method) gets its full method name when
    exactly one method of the test file starts with it. With `--repo` the file is read in the clone, at the failing
    commit, else on the PR's base branch, else on scan.json `base_branch`; otherwise the name the previous parse
    found for the same job is kept, so `all` gives the same output with or without `--repo`."""
    repo, files = getattr(args, "repo", None), {}
    scan = jload(p(args, "scan.json"), {}) or {}
    before = {}
    for r in old:
        before.setdefault(r["job_id"], []).append(r["key"])

    def methods(rev, path):
        if (rev, path) not in files:
            r = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True, text=True)
            files[rev, path] = re.findall(r"function\s+(\w+)\s*\(", r.stdout) if r.returncode == 0 else None
        return files[rev, path]
    for r in recs:
        if not r["key"].endswith("…"):
            continue
        cut, found = r["key"][:-1], []
        if repo and test_path(r["key"]):
            revs = [r.get("sha"), r.get("base") and f"origin/{r['base']}",
                    scan.get("base_branch") and f"origin/{scan['base_branch']}"]
            known = next((m for m in (methods(rev, test_path(r["key"])) for rev in revs if rev and rev != "?")
                          if m is not None), [])
            found = [f"{cut.split('::', 1)[0]}::{m}" for m in known if m.startswith(cut.split("::", 1)[1])]
        if len(found) != 1:
            found = [k for k in before.get(r["job_id"], []) if k.startswith(cut) and not k.endswith("…")]
        if len(set(found)) == 1:
            r["key"] = found[0]


XML_FORBIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")  # a test may print them; XML has no way to hold them


def junit_excerpt(el, own):
    """The line of a JUnit <failure> or <error> that says what went wrong: the first one that is neither the test's own
    name (`own`) nor a line of a JavaScript stack; an error with no message is told apart by where it was thrown."""
    lines = [clean(l).strip() for l in (el.text or "").splitlines()]
    stack = next((l for l in lines if re.match(r"at \S", l)), "")
    said = next((l for l in lines if l and l != own and not re.match(r"at \S", l)), "")
    said = said or clean((el.get("message") or "").strip().split("\n")[0]).strip()
    if stack and (not said or re.fullmatch(r"\w*Error:?", said)):
        said = f"{said} {stack}".strip()
    return said or el.get("type") or el.tag


def parse_junit(text):
    """(records, readable) of a JUnit report: one record per <failure> or <error> of a <testcase>, keyed `Class::method` as
    parse_phpunit does (`data_set_in_key`, `ignore_key_prefixes`), or `<class>::<name>` for another runner. `component`:
    the test's file, without parser `report_root`. A report may hold several XML documents, one per process. A failure
    whose message matches an infrastructure rule (INFRA_KEYS + scan.json infra) is no test's: one `infra` record per key,
    however many tests the outage failed."""
    import xml.etree.ElementTree as ET
    opts, out, readable = parser_opts("phpunit"), [], True
    for doc in re.split(r"(?=<\?xml )", text):
        if not doc.strip():
            continue
        try:
            root = ET.fromstring(XML_FORBIDDEN.sub("", doc.strip()).encode("utf-8", errors="replace"))
        except ET.ParseError:  # a process killed while it wrote its report
            readable = False
            continue
        for tc in root.iter("testcase"):
            cls, name = tc.get("class") or tc.get("classname") or "?", tc.get("name") or "?"
            if any(cls.startswith(px) for px in opts.get("ignore_key_prefixes", [])):
                continue
            own, key = f"{cls}::{name}", f"{cls}::{name}"[:300]
            m = re.match(r"\w+", name) if "\\" in cls else None
            if m:
                ds = DATA_SET.match(name, m.end()) if opts.get("data_set_in_key") else None
                key = f"{cls}::{m.group(0)}" + (f"@{next(g for g in ds.groups() if g is not None)}" if ds else "")
            file = re.sub(CFG["report_root"], "", tc.get("file") or "") if CFG.get("report_root") else tc.get("file")
            for el in tc:
                if el.tag not in ("failure", "error"):
                    continue
                said = junit_excerpt(el, own)
                rec = {"key": key, "kind": "test", "section": el.tag, "excerpt": said[:200], "component": file or None}
                if INFRA.search(said):
                    rec = {"key": next(k for pat, k in INFRA_KEYS if re.search(pat, said)), "kind": "infra", "section": "infra",
                           "excerpt": scrub(said)[:200], "component": None}
                    if any(x["key"] == rec["key"] for x in out):
                        continue
                out.append(rec)
    return out, readable


MERGE_LINE = re.compile(r"\bMerge ([0-9a-f]{40}) into ([0-9a-f]{40})\b")
MERGE_LINE_WITHIN = 20000  # lines: the checkout is one of the first steps


def tested_base(args, job_id, head):
    """The base commit (10 characters) that a pull request's job tested `head` merged into, from the line of
    actions/checkout in its cached log, `HEAD is now at 1a2b3c4 Merge <head> into <base>`; "" when the log has none."""
    for n, l in enumerate(raw_log_lines(args, job_id)):
        m = MERGE_LINE.search(l) if " into " in l else None
        if m and head and m[1].startswith(head):
            return m[2][:10]
        if n >= MERGE_LINE_WITHIN:
            break
    return ""


def job_records(args, job):
    """The records one cached job log gives, before the run fields are added: parse_lines, else one UNATTRIBUTED
    record (from the log's last lines), each key + kind once. Depends only on the log, the job meta, the scan.json
    parser block and the code parser_source_key covers: what the parse cache (parse_cache_key) keeps."""
    if job.get("format") == "junit":
        text = read_log(args, job["id"])
        failures, readable = parse_junit(text)
        failures = failures[:CFG.get("report_max_failures")]
        if not failures:
            failures = [{"key": f"UNATTRIBUTED {short_job(job['name'])}", "kind": "unattributed", "section":
                         "no JUnit report" if not text.strip() else "no failed test in the JUnit report" if readable
                         else "JUnit report not readable", "excerpt": "", "component": None}]
        lines = []
    else:
        failures, lines = parse_lines(log_lines(args, job["id"]))
    if not failures:
        end = next((k for k, l in enumerate(lines) if "Process completed with exit code" in l), len(lines))
        tail = [l for l in lines[:end] if l.strip() and not l.startswith("##[")][-3:]
        reason = "log head truncated" if job.get("truncated") else "no numbered failure in log"
        hint = next((l for l in reversed(lines) if re.search(r"Remaining (direct|indirect) deprecation|Unsilenced", l)), "")
        failures = [{"key": f"UNATTRIBUTED {short_job(job['name'])}", "kind": "unattributed", "section": reason,
                     "excerpt": (hint or " | ".join(tail))[:200], "component": None}]
    out, seen = [], set()
    for f_ in failures:
        ident = (f_["key"], f_["kind"])
        if ident in seen:  # PHPUnit repeats the same deprecation N times per job
            continue
        seen.add(ident)
        f_.pop("raw", None)  # cmd_parse drops it too
        out.append(f_)
    return out


def root_name(x):
    """The name an attribute or subscript chain starts from (`X` for `X.a[0].b`), else None."""
    import ast
    while isinstance(x, (ast.Attribute, ast.Subscript)):
        x = x.value
    return x.id if isinstance(x, ast.Name) else None


@functools.lru_cache(maxsize=32)  # a pure function of the source, over a second a call
def parser_source_key(src):
    """sha1 of the code job_records runs, from this script's source `src`: the top-level functions, classes and
    assignments it reaches by name, transitively; every top-level function, and the __main__ guard, that writes a
    reached global X (`global X`, X at the root of a stored or deleted target, `X[a].b = `, `del X[0]`, or of any
    method call, `X.m(...)`: apply_parser_config; in the guard, module scope, also `X = ` and `del X`), CFG aside:
    cmd_parse hashes its value; and every top-level statement that is not a def, a class, an assignment, an import,
    the docstring or the __main__ guard. Each one is hashed as its ast.dump (a comment does not change the key, a
    decorator or a Python upgrade does), sorted, so moving code does not change the key; any other edit (collect,
    classify, report...) leaves it alone. Limit: a write through an alias (`k = INFRA_KEYS; k.pop()` in an unreached
    function or in the guard) is not seen."""
    import ast
    import hashlib
    tree = ast.parse(src)
    defs, writers, always = {}, {}, []
    for k, node in enumerate(tree.body):
        guard = (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                 and isinstance(node.test.left, ast.Name) and node.test.left.id == "__name__")
        if guard or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not guard:
                defs.setdefault(node.name, []).append(node)
            for x in ast.walk(node):
                names = x.names if isinstance(x, ast.Global) else []
                if isinstance(x, (ast.Attribute, ast.Subscript)) and isinstance(x.ctx, (ast.Store, ast.Del)):
                    names = [root_name(x)]
                elif isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute):
                    names = [root_name(x.func)]
                elif guard and isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)):
                    names = [x.id]
                for name in names:
                    if name:
                        writers.setdefault(name, []).append(node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        defs.setdefault(x.id, []).append(node)
        elif not (isinstance(node, (ast.Import, ast.ImportFrom))
                  or k == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            always.append(node)  # e.g. INFRA_KEYS.append(...) between two assignments
    nodes = {id(n): n for n in always}
    seen, todo = set(), ["job_records"] + [x.id for n in always for x in ast.walk(n) if isinstance(x, ast.Name)]
    while todo:
        name = todo.pop()
        if name in seen or name not in defs:
            continue
        seen.add(name)
        for node in defs[name] + (writers.get(name, []) if name != "CFG" else []):  # CFG's value is in the key
            if id(node) not in nodes:
                nodes[id(node)] = node
                todo += [x.id for x in ast.walk(node) if isinstance(x, ast.Name)]
    h = hashlib.sha1()
    for seg in sorted(ast.dump(n) for n in nodes.values()):  # decorators in, comments and blank lines out
        h.update(seg.encode() + b"\0")
    return h.hexdigest()


def own_parser_key():
    """parser_source_key of this script, kept in .cache/parser-key/ under the script's hash and the Python version."""
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        src = f.read()
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "parser-key",
                        hashlib.sha1((sys.version + src).encode()).hexdigest() + ".json")
    key = jload(path)
    if not key:
        key = parser_source_key(src)
        jdump(path, key)
    return key


def parse_cache_key(args, job_id, code_key):
    """sha1 of what job_records reads: `code_key` (parser_source_key + the scan.json parser block), the job meta and the
    cached log's bytes. The parse cache, cache/parse/<job>.json, is reused only under the same key."""
    import hashlib
    h = hashlib.sha1(code_key.encode())
    for path in (p(args, "cache", "jobs", f"{job_id}.json"), log_file(args, job_id)):
        h.update(b"\0" + (os.path.basename(path).encode() if path else b"-") + b"\0")
        if path:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
    return h.hexdigest()


PARSE_POOL_MIN = 4  # logs to read under which one process does it: starting others costs more


def parsed_logs(args, jobs):
    """job_records of each job, in order: with PARSE_POOL_MIN logs or more, on every core. The processes are forked, so they
    hold this directory's configuration, which is global."""
    if len(jobs) < PARSE_POOL_MIN or "fork" not in multiprocessing.get_all_start_methods():
        yield from (job_records(args, job) for job in jobs)
        return
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(min(len(jobs), os.cpu_count() or 1), multiprocessing.get_context("fork")) as pool:
        yield from pool.map(functools.partial(job_records, args), jobs)


def cmd_parse(args):
    """--strict (also rebuild-check --from-cache): a cached full log is the only source of its job's records.
    Incremental: a job whose parse_cache_key is unchanged takes its records from cache/parse/ (git-ignored) instead of
    re-reading its log; --full re-reads every log. The output is the same either way."""
    import hashlib
    strict = getattr(args, "strict", False)
    use_cache = getattr(args, "parse_cache", True)  # rebuild-check --from-cache: neither read nor write it
    reuse = use_cache and not getattr(args, "full", False)
    code_key = ""
    metas = sorted(glob.glob(p(args, "cache", "jobs", "*.json")))
    if metas and use_cache:
        code_key = hashlib.sha1((own_parser_key() + json.dumps(CFG, sort_keys=True)).encode()).hexdigest()
    out, cached_jobs, tails, reparsed, onto = [], set(), set(), 0, {}
    ledger = load_ledger(args)
    jobs = [jload(x) for x in metas]
    keys = {job["id"]: parse_cache_key(args, job["id"], code_key) if use_cache else None for job in jobs}
    hits = {}
    for job in jobs if reuse else ():
        hit = jload(p(args, "cache", "parse", f"{job['id']}.json"))
        if hit and hit.get("key") == keys[job["id"]]:
            hits[job["id"]] = hit
    fresh = parsed_logs(args, [job for job in jobs if job["id"] not in hits])
    for job in with_progress("parse: job logs", jobs):
        cached_jobs.add(job["id"])
        if job.get("truncated"):
            tails.add(job["id"])
        run = jload(p(args, "cache", "runs", f"{job['run_id']}.json"), {}) or {}
        if not run.get("branch") and job["run_id"] in ledger:
            # A log fetched by hand (save_job only) has no cache/runs file: take the run from runs.jsonl,
            # or every record of that job would be rewritten with branch "?" and no date.
            row = ledger[job["run_id"]]
            run = {**{k: row.get(k) for k in ("branch", "workflow", "event", "sha", "base", "project") if row.get(k)},
                   "created_at": row.get("date") or "", **{k: v for k, v in run.items() if v}}
        base = {"run_id": job["run_id"], "job_id": job["id"], "job": short_job(job["name"]),
                "branch": run.get("branch", "?"), "workflow": run.get("workflow", "?"),
                "event": run.get("event", "?"), "sha": run.get("sha", "?"),
                "date": (run.get("created_at") or "")[:10]}
        base.update({k: run[k] for k in ("base", "project") if run.get(k)})
        key, hit = keys[job["id"]], hits.get(job["id"])
        merged = base["event"] == "pull_request"  # the only runs whose log names the base commit they tested
        if hit:
            recs = hit["records"]
        else:
            recs = next(fresh)
            reparsed += 1
        at = "" if not merged else hit["onto"] if hit and "onto" in hit else tested_base(args, job["id"], run.get("sha"))
        if use_cache and (not hit or merged and "onto" not in hit):
            jdump(p(args, "cache", "parse", f"{job['id']}.json"), {"key": key, "records": recs, **({"onto": at} if merged else {})})
        if at:
            onto.setdefault(job["run_id"], at)
        out += [{**base, **{k: v for k, v in f_.items() if k != "raw"}} for f_ in recs]  # raw: the matched log line, not kept
    if use_cache:  # entries of jobs no longer in cache/jobs
        for path in glob.glob(p(args, "cache", "parse", "*.json")):
            if not os.path.basename(path)[:-5].isdigit() or int(os.path.basename(path)[:-5]) not in cached_jobs:
                os.remove(path)
    # records of jobs whose log is not in this cache (older scans, other agents) are kept, and so are the
    # attributed records of a cached job that now parses as UNATTRIBUTED only (a shorter, tail-only log);
    # strict keeps the latter only where the job's metadata says the cached log is a tail
    old = load_grouped(args)
    if any(r["key"].endswith("…") for r in out):
        resolve_cut_names(args, out, [{"job_id": job["job_id"], "key": fields["key"]} for fields, jobs_ in old for job in jobs_
                                      if job["job_id"] in cached_jobs])
    new_kinds = {}
    for r in out:
        new_kinds.setdefault(r["job_id"], set()).add(r["kind"])

    def stays(job_id, kind):
        return job_id not in cached_jobs or (new_kinds.get(job_id) == {"unattributed"} and kind != "unattributed"
                                             and (not strict or job_id in tails))
    failures = [(fields, [job for job in jobs_ if stays(job["job_id"], fields["kind"])]) for fields, jobs_ in old] + grouped(out)
    # a job with attributed records (e.g. found later by `resolve`) drops its UNATTRIBUTED record
    attributed = {job["job_id"] for fields, jobs_ in failures if fields["kind"] != "unattributed" for job in jobs_}
    failures = [(fields, jobs_ if fields["kind"] != "unattributed" else [job for job in jobs_ if job["job_id"] not in attributed])
                for fields, jobs_ in failures]
    listing = load_allruns(args)
    for fields, _ in failures:
        fields["sig"] = sig_of(fields["kind"], fields.get("excerpt", ""))
    for job in {id(job): job for _, jobs_ in failures for job in jobs_}.values():
        job.update(with_listing({k: job[k] for k in RUN_FIELDS if k in job}, listing.get(job["run_id"])))
    failures = in_order(failures)
    write_ledger(args, failures, strict, listing, onto)
    write_failures(args, failures)
    total = sum(len(jobs_) for _, jobs_ in failures)
    args.reparsed = reparsed
    print(f"{total} failure records ({len(cached_jobs)} jobs in cache, {reparsed} parsed, "
          f"{len(cached_jobs) - reparsed} from cache/parse)", file=sys.stderr)


def write_ledger(args, failures, strict=False, listing=None, onto=None):
    """runs.jsonl: one line per processed run (a run with at least one parsed job log). strict: rows and job ids
    come from the cache and the records only; the previous file still fills the fields of a run that is not cached.
    `listing` (allruns.jsonl rows by run id) completes each row's run fields (with_listing), as parse does its records.
    `onto`: {run id: base commit its pull request was tested merged into} (tested_base)."""
    ledger = load_ledger(args)
    listing = listing or {}
    runs = {}
    for meta_path in sorted(glob.glob(p(args, "cache", "jobs", "*.json"))):
        job = jload(meta_path)
        runs.setdefault(job["run_id"], {"failed": set(), "parsed": set(), "unattributed": set()})["failed"].add(job["id"])
    first, seen = {}, {}
    for fields, jobs in failures:
        seen.update((job["job_id"], (job["run_id"], fields["kind"] == "unattributed")) for job in jobs)
        for job in jobs:
            first.setdefault(job["run_id"], job)
    for jid, (rid, unattributed) in seen.items():
        e = runs.setdefault(rid, {"failed": set(), "parsed": set(), "unattributed": set()})
        e["failed"].add(jid)
        e["unattributed" if unattributed else "parsed"].add(jid)
    rows = []
    for rid in sorted(set(runs) | (set() if strict else set(ledger))):
        old = ledger.get(rid, {})
        kept = {} if strict else old
        cached = jload(p(args, "cache", "runs", f"{rid}.json"), {}) or {}
        rec = first.get(rid, {})
        e = runs.get(rid, {"failed": set(), "parsed": set(), "unattributed": set()})
        pr_base_ = cached.get("base") or old.get("base") or rec.get("base")
        fields = with_listing({
            **({"base": pr_base_} if pr_base_ else {}),
            "workflow": cached.get("workflow") or old.get("workflow") or rec.get("workflow", "?"),
            "event": cached.get("event") or old.get("event") or rec.get("event", "?"),
            "branch": cached.get("branch") or old.get("branch") or rec.get("branch", "?"),
            "sha": cached.get("sha") or old.get("sha") or rec.get("sha", "?"),
            "date": (cached.get("created_at") or "")[:10] or old.get("date") or rec.get("date", "?"),
            **{k: v for k in GITLAB_ROW_FIELDS if (v := cached.get(k) or old.get(k))},
        }, listing.get(rid))
        at = (onto or {}).get(rid) or old.get("onto")
        rows.append({
            **fields,
            **({"onto": at} if at else {}),
            "run_id": rid,
            "conclusion": cached.get("conclusion") or old.get("conclusion") or "failure",
            "failed_job_ids": sorted(e["failed"] | set(kept.get("failed_job_ids", []))),
            "parsed_job_ids": sorted(e["parsed"] | set(kept.get("parsed_job_ids", []))),
            "unattributed_job_ids": sorted((e["unattributed"] | set(kept.get("unattributed_job_ids", [])))
                                           - (e["parsed"] - e["unattributed"])),
        })
    with open(p(args, "runs.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- classify
BROKEN_RUN_MAX_ENTRIES = 200  # scan.json broken_run_max_entries when the key is absent; 0 turns the filter off


def entry_id(r):
    """The backlog id (`key#sig`) of a failures.jsonl record."""
    return f"{r['key']}#{r.get('sig') or sig_of(r['kind'], r.get('excerpt', ''))}"


def broken_runs(failures, limit, maintained, passed=()):
    """{run_id: distinct entries} of the runs broken as a whole (scan.json broken_run_max_entries; 0 = off): more than
    `limit` distinct entries (key#sig, every kind) failed in the run, and its own branch (own_head) does not match
    `maintained`, a compiled regex: a break on a maintained branch stays in the backlog. Nor a run whose failed jobs all
    passed on a re-run (`passed`: passed_ids()): the same commit went green, so the branch did not break the suite.
    classify leaves the failures of these runs out of the backlog; failures.jsonl keeps them."""
    if not limit:
        return {}
    ids, branch, failed = {}, {}, set()
    for fields, jobs in failures:
        eid = entry_id(fields)
        for job in jobs:
            ids.setdefault(job["run_id"], set()).add(eid)
    for job in {id(job): job for _, jobs in failures for job in jobs}.values():
        branch[job["run_id"]] = job.get("branch") or ""
        if not passed_on_rerun(job, passed):
            failed.add(job["run_id"])
    return {rid: len(s) for rid, s in sorted(ids.items())
            if len(s) > limit and rid in failed and not maintained.search(own_head(branch[rid]) or "")}


def between_greens(ledger, allruns):
    """Ids of the runs that stand between two green runs of their workflow and branch."""
    seq, out = {}, set()
    unlisted = [{**r, "created_at": f"{r.get('date') or ''}T00:00:00Z"} for rid, r in ledger.items() if rid not in allruns]
    for r in [*allruns.values(), *unlisted]:  # a failed run that was read but that the listing lacks still stands there
        if r.get("conclusion") in ("success", "failure"):
            seq.setdefault((r.get("workflow"), r.get("branch")), []).append((r.get("created_at") or "", r["run_id"], r["conclusion"]))
    for rows in seq.values():
        rows.sort()
        out.update(cur[1] for before, cur, after in zip(rows, rows[1:], rows[2:]) if before[2] == after[2] == "success")
    return out


MASS_ALERT_MIN = 20  # distinct test methods of one job with one signature: a mass failure that mass_alerts looks at


def mass_alerts(failures, ledger, allruns, maintained):
    """[{sig, message, tests, runs, jobs, branches, first_seen, last_seen, why}] of the mass failures that may be flaky: one
    problem (one signature) fails MASS_ALERT_MIN test methods or more (data sets folded) of a job, so the rules above call
    each of its entries real, yet
      - `rerun`: such a job passed on a re-run of the same commit; or
      - `between`: every run where it happened is on a maintained branch (`maintained`, a compiled regex) and stands between
        two green runs of its workflow and branch. On another branch, the next commit mended what the last one broke.
    A question for the triage, never a verdict: a dependency released in between turns a run green too. `failures`: every one
    of the tests, those of runs left out as broken included, without what known_breakages explains."""
    passed, methods, by_sig = passed_ids(ledger, allruns), {}, {}
    tests = [(entry_id(fields).rsplit("#", 1)[1], fields, jobs) for fields, jobs in failures if fields["kind"] == "test"]
    for sig, fields, jobs in tests:
        method = method_of(fields["key"])
        for job in jobs:
            methods.setdefault((sig, job["job_id"]), set()).add(method)
    mass = {k for k, v in methods.items() if len(v) >= MASS_ALERT_MIN}
    if not mass:
        return []
    for sig, fields, jobs in tests:
        by_sig.setdefault(sig, []).extend((fields, job) for job in jobs if (sig, job["job_id"]) in mass)
    beside, out = between_greens(ledger, allruns), []
    for sig, found in by_sig.items():
        if not found:
            continue
        rs = [job for _, job in found]
        message = min(found, key=lambda x: (x[0]["key"], x[1]["run_id"], x[1]["job_id"]))[0]["excerpt"]
        why = ["rerun"] * any(passed_on_rerun(r, passed) for r in rs) + ["between"] * all(
            r["run_id"] in beside and maintained.search(own_head(r.get("branch") or "") or "") for r in rs)
        if why:
            days = sorted(r["date"][:10] for r in rs)
            out.append({"sig": sig, "message": message, "tests": max(len(methods[sig, r["job_id"]]) for r in rs),
                        "runs": sorted({r["run_id"] for r in rs}), "jobs": sorted({r["job_id"] for r in rs}),
                        "branches": sorted({r.get("branch") or "" for r in rs}), "first_seen": days[0], "last_seen": days[-1], "why": why})
    return sorted(out, key=lambda a: (a["last_seen"], a["sig"]), reverse=True)


STEP_ALERT_RUNS, STEP_ALERT_BRANCHES, STEP_ALERT_DAYS, STEP_ALERT_SHARE = 3, 2, 2, 4  # see step_alerts
STEP_NOISE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|[0-9]+")  # the runner's script names, numbers


def step_alerts(backlog, ledger, allruns):
    """[{type: "step", sig, entry, message, tests: 0, runs, jobs, branches, first_seen, last_seen, seen_in, why}] of the CI steps
    outside the tests (kind `setup`, always class real) that fail now and then with one message (STEP_NOISE apart): a tool that
    setup-php could not download. Its telling runs passed on a re-run of the same commit (`rerun`) or stand between two green
    runs of their workflow and branch (`between`). An alert needs STEP_ALERT_RUNS of them, on STEP_ALERT_BRANCHES branches,
    STEP_ALERT_DAYS days apart, and one run in STEP_ALERT_SHARE among all those with the message (`seen_in`): a check that
    branches break themselves (code style, static analysis) is mended by the next commit now and then, and most often is not.
    A question for the triage, like mass_alerts."""
    import datetime as dt
    passed, beside, out = passed_ids(ledger, allruns), between_greens(ledger, allruns), []
    for eid, e in sorted(backlog.items()):
        if e["kind"] != "setup":
            continue
        by_message = {}
        for o in e["occurrences"]:
            by_message.setdefault(STEP_NOISE.sub("0", (o.get("excerpt") or "").strip()), []).append(o)
        for message, occ in sorted(by_message.items()):
            rerun = [o for o in occ if passed_on_rerun(o, passed)]
            again = {o["run_id"] for o in rerun}
            between = [o for o in occ if o["run_id"] in beside and o["run_id"] not in again]
            told, runs = rerun + between, {o["run_id"] for o in occ}
            days = sorted({(o.get("date") or "")[:10] for o in told} - {""})
            n = len({o["run_id"] for o in told})
            if (n < STEP_ALERT_RUNS or n * STEP_ALERT_SHARE < len(runs) or len({o.get("branch") for o in told}) < STEP_ALERT_BRANCHES
                    or not days or (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days < STEP_ALERT_DAYS):
                continue
            out.append({"type": "step", "sig": "step-" + hashlib.sha1(f"{eid} {message}".encode()).hexdigest()[:8], "entry": eid, "message": occ[-1]["excerpt"].strip(),
                        "tests": 0, "runs": sorted({o["run_id"] for o in told}), "jobs": sorted({o["job_id"] for o in told}),
                        "branches": sorted({o.get("branch") or "" for o in told}), "first_seen": days[0], "last_seen": days[-1],
                        "seen_in": len(runs), "why": ["rerun"] * bool(rerun) + ["between"] * bool(between)})
    return sorted(out, key=lambda a: (a["last_seen"], a["sig"]), reverse=True)


RED_DAYS = 7  # a maintained branch that fails the same way for as long is a lead: a break upstream left aside
RED_AGAIN_DAYS = 14  # a lead closed because someone is on it comes back after as long, when the branch is still red
LEAD_ID = re.compile(r"(.+@.+)@([0-9]+)")  # <workflow>@<branch>@<run id>


def red_series(backlog, ledger, allruns, maintained, skip=()):
    """What red_leads reads: {(workflow, branch): (its push and schedule runs that ended green or red, oldest first, as
    (created_at, run id, conclusion), {entry id: indexes of the red runs it failed in})}, maintained branches only
    (`maintained`, a compiled regex), those of `skip` (scan.json out_of_scope_branches) left out. Entries: class real,
    without the deprecations and notices, which fail nothing by themselves."""
    seq, place = {}, {}
    unlisted = [{**r, "created_at": f"{r.get('date') or ''}T00:00:00Z"} for rid, r in ledger.items() if rid not in allruns]
    for r in [*allruns.values(), *unlisted]:
        if (r.get("event") in ("push", "schedule") and r.get("conclusion") in ("success", "failure")
                and maintained.search(own_head(r.get("branch") or "") or "") and not out_of_scope(skip, r["branch"])):
            seq.setdefault((r.get("workflow") or "", r["branch"]), []).append((r.get("created_at") or "", r["run_id"], r["conclusion"]))
    for k, rows in seq.items():
        rows.sort()
        place.update({run: (k, i) for i, (_, run, concl) in enumerate(rows) if concl == "failure"})
    fails = {k: {} for k in seq}
    for eid, e in sorted(backlog.items()):
        if ((e.get("classification_override") or e["classification"]) != "real" or e["kind"] in ("deprecation", "notice")
                or str(e.get("reason") or "").startswith("deprecation")):
            continue
        for o in e["occurrences"]:
            if o["run_id"] in place:
                k, i = place[o["run_id"]]
                fails[k].setdefault(eid, set()).add(i)
    return {k: (rows, fails[k]) for k, rows in seq.items()}


def red_lead(backlog, series, k, i, until=""):
    """The lead of workflow and branch `k` at its run number `i`, or None. An entry's streak is the runs in a row that it failed
    in, run `i` among them, 2 at least. All of them hold run `i`, so they are one lead: one breakage never gets two fixers.
    With `until`, the last day scanned, a streak counts only from RED_DAYS on, and when it failed on 2 days or more: two runs
    a minute apart may be one bad moment of the CI. `also`: the other entries of class real that failed in that run. `spans`: the
    first and last day of each streak, which tell two breakages of one branch apart."""
    import datetime as dt
    rows, fails = series[k]
    streaks, also = [], []
    for eid, at in fails.items():
        if i not in at:
            continue
        lo = hi = i
        while lo - 1 in at:
            lo -= 1
        while hi + 1 in at:
            hi += 1
        days = {rows[x][0][:10] for x in range(lo, hi + 1)}
        old = not until or (len(days) > 1 and min(days) <= str(dt.date.fromisoformat(until) - dt.timedelta(days=RED_DAYS)))
        (streaks if hi > lo and old else also).append((lo, hi, eid))
    if not streaks:
        return None
    lo, hi = min(x[0] for x in streaks), max(x[1] for x in streaks)
    ids, runs = [x[2] for x in sorted(streaks)], [run for _, run, _ in rows[lo:hi + 1]]
    said = list(dict.fromkeys(o["excerpt"][:160] for eid in ids for o in backlog[eid]["occurrences"][-1:]))
    green = [(at, run) for at, run, concl in rows[:lo] if concl == "success"]
    return {"type": "red-branch", "sig": f"{k[0]}@{k[1]}@{runs[0]}", "workflow": k[0], "branches": [k[1]], "message": said[0],
            "messages": said[:5], "entries": ids, "spans": {eid: [rows[x][0][:10], rows[y][0][:10]] for x, y, eid in streaks}, "also": sorted(x[2] for x in also), "tests": len(ids), "runs": runs,
            "first_seen": rows[lo][0][:10], "last_seen": rows[hi][0][:10], "last_run": rows[-1][0][:10],
            "last_green": {"run": green[-1][1], "date": green[-1][0][:10]} if green else {},
            "red": hi == len(rows) - 1, "why": ["red-branch"]}


def red_leads(backlog, series, until):
    """The maintained branches that stay red: the red_lead of each workflow and branch at its last run, the last failure first.
    A question for the triage, like mass_alerts: someone upstream may be on it. No `until`, no lead."""
    out = [red_lead(backlog, series, k, len(rows) - 1, until) for k, (rows, _) in sorted(series.items())] if until else []
    return sorted((x for x in out if x), key=lambda a: (a["last_seen"], a["sig"]), reverse=True)


def lead_named(a, name):
    """Does `name` (a cause's `lead`, a closing's key) name the red-branch alert `a`? The run it names is one of the lead's: an
    older entry that joins the streak moves its first run, not the lead."""
    m = LEAD_ID.fullmatch(name or "")
    return bool(m and a.get("type") == "red-branch" and m[1] == f"{a['workflow']}@{a['branches'][0]}" and int(m[2]) in a["runs"])


def lead_causes(args):
    """The causes whose `lead` still answers for a red branch: not those whose record has ended (fix-states.json, beside the state
    directories). A branch can be broken in two ways at once: red after the fix of one, it needs a cause again."""
    states = (jload(os.path.join(os.path.dirname(os.path.abspath(args.dir)), "fix-states.json"), {}) or {}).get("states") or {}
    return {s: c for s, c in load_causes(args).items() if c.get("lead") and states.get(c.get("board")) not in (
        "merged", "already-fixed", "closed", "dropped")}


def lead_state(a, causes, done, until):
    """`ruled` once a cause of lead_causes names the lead (`cause --lead`); `closed` by the triage, for good with `--final`, else for
    RED_AGAIN_DAYS; else `open`."""
    import datetime as dt
    if any(lead_named(a, c["lead"]) for c in causes.values()):
        return "ruled"
    for name, x in done.items():
        if lead_named(a, name) and (x.get("final") or until < str(dt.date.fromisoformat(x["on"]) + dt.timedelta(days=RED_AGAIN_DAYS))):
            return "closed"
    return "open"


def alert_states(args):
    """The mass_alerts, step_alerts and red_leads of the last classify (out/alerts.json), each with its `state`: `closed`, by the
    triage (alerts.json: signature -> {why, by, on, runs}) and no other run since; `ruled`, every entry of the signature (a CI
    step: its entry) is accepted as flaky or infrastructure (a cause, or that override); else `open`. A closed one opens again when it happens in a run its
    closing did not know. The other rulings (not-flaky, real, fixed, a watch) never close an alert: they were made on the
    runs of their day, and a green re-run since may prove them wrong. A red branch: lead_state."""
    ensure_out(args)
    causes, until = lead_causes(args), (jload(p(args, "scan.json"), {}) or {}).get("until") or ""
    done, ruled = jload(p(args, "alerts.json"), {}) or {}, {}
    for eid, e in (jload(outp(args, "backlog.json"), {}) or {}).items():
        if e["kind"] in ("test", "setup"):
            ruled.setdefault(e["sig"] if e["kind"] == "test" else eid, []).append(bool(e.get("cause")) or e.get("classification_override") in TEST_CLASSES + ("infra",))
    out = []
    for a in jload(outp(args, "alerts.json"), []) or []:
        if a.get("type") == "red-branch":
            out.append({**a, "state": lead_state(a, causes, done, until)})
            continue
        closed = a["sig"] in done and set(a["runs"]) <= set(done[a["sig"]]["runs"])
        out.append({**a, "state": "closed" if closed else "ruled" if all(ruled.get(a.get("entry") or a["sig"]) or [False]) else "open"})
    return out


WONTFIX_REPEAT_RUNS = 3  # runs after the day of a `wontfix` that ask for a second look at it


def wontfix_repeats(backlog):
    """The flaky or unsorted tests, the jobs that name no test and the CI environment entries ruled `wontfix` that failed in
    WONTFIX_REPEAT_RUNS runs or more on a UTC day strictly after `ruled_on`, the most runs first: [{id, ruled_on, runs, last_seen}].
    The ruling may say "it does not come back", and an entry of kind `unattributed` or `infra` has one signature for ever: it
    may hold another failure since. Not one with a recorded fix (fix_check follows it), nor one with no `ruled_on`."""
    out = []
    for eid, e in backlog.items():
        if (e.get("status") != "wontfix" or not e.get("ruled_on") or e.get("fixed_by")
                or e["kind"] not in ("test", "unattributed", "infra")
                or (e.get("classification_override") or e["classification"]) not in LINK_CLASSES + ("infra",)):
            continue
        since = {o["run_id"]: o["date"][:10] for o in e["occurrences"] if (o.get("date") or "")[:10] > e["ruled_on"]}
        if len(since) >= WONTFIX_REPEAT_RUNS:
            out.append({"id": eid, "ruled_on": e["ruled_on"], "runs": sorted(since), "last_seen": max(since.values())})
    return sorted(out, key=lambda a: (-len(a["runs"]), a["id"]))


def new_infra(backlog, skip=()):
    """Ids of the CI environment entries (class infra) nobody has ruled: no override, status new, no cause, a failure in scope.
    No candidate file shows them, so `alerts` lists them and `pipe` counts them there."""
    return sorted(eid for eid, e in backlog.items() if e["classification"] == "infra" and not e.get("classification_override")
                  and (e.get("status") or "new") == "new" and not e.get("cause") and in_scope(e, skip))


def cmd_alerts(args):
    """Print the open alerts of the state directory (--all: every one), or close one: --close SIG --why ... --by ..."""
    alerts = alert_states(args)
    if args.close:
        a = next((a for a in alerts if a["sig"] == args.close), None)
        if not a:
            sys.exit(f"alerts: no alert with the signature {args.close} in {args.dir}")
        if not (args.why or "").strip() or not (args.by or "").strip():
            sys.exit("alerts --close: needs --why (what it was, and how it is known) and --by")
        done = jload(p(args, "alerts.json"), {}) or {}
        final = getattr(args, "final", False)
        if final and a.get("type") != "red-branch":
            sys.exit("alerts --final: only for a branch that stays red; the alert of a mass failure opens again in a new run")
        done[a["sig"]] = {"why": args.why.strip(), "by": args.by.strip(), "on": time.strftime("%Y-%m-%d", time.gmtime()), "runs": a["runs"],
                          **({"final": True} if final else {})}
        jdump(p(args, "alerts.json"), done)
        print(f"alert {a['sig']}: closed", file=sys.stderr)
        return
    shown = [a for a in alerts if args.all or a["state"] == "open"]
    for a in shown:
        if a.get("type") == "red-branch":
            green = f"last green {a['last_green']['date']} (run {a['last_green']['run']})" if a["last_green"] else "no green run known"
            print(f"{a['sig']} | {a['state']} | red-branch | {a['tests']} entries | red since {a['first_seen']}, {green}, last run {a['last_run']} | "
                  f"{len(a['runs'])} runs ({', '.join(map(str, a['runs'][-3:]))}) | {a['message']}")
            continue
        size = f"CI step, {len(a['runs'])} of {a['seen_in']} runs tell" if a.get("type") == "step" else f"up to {a['tests']} tests a job"
        print(f"{a['sig']} | {a['state']} | {' + '.join(a['why'])} | {size} | {a['first_seen']}..{a['last_seen']} | "
              f"{len(a['runs'])} runs ({', '.join(map(str, a['runs'][:5]))}) | {', '.join(a['branches'][:3])} | {a['message']}")
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    fresh = new_infra(backlog, tuple((jload(p(args, "scan.json"), {}) or {}).get("out_of_scope_branches", [])))
    for eid in fresh:
        occ = backlog[eid]["occurrences"]
        print(f"infra | new | {eid} | {len({o['run_id'] for o in occ})} runs, the last on {max(o.get('date') or '' for o in occ)}")
    again = wontfix_repeats(backlog)
    for a in again:
        print(f"wontfix | open | {a['id']} | {len(a['runs'])} runs since {a['ruled_on']}, the last on {a['last_seen']} "
              f"({', '.join(map(str, a['runs'][-3:]))})")
    print(f"alerts: {len(shown)} shown, {sum(a['state'] == 'open' for a in alerts)} open of {len(alerts)}"
          + (f"; {len(fresh)} new CI environment entries: give each its cause, or annotate --status wontfix" if fresh else "")
          + (f"; {len(again)} wontfix that failed again: lift the verdict, or annotate --status wontfix once more" if again else ""),
          file=sys.stderr)


def mass_reason(free, rules, manual=None):
    """Reason string when every occurrence is part of a commit-wide breakage, else None. An occurrence is part of one
    when its job failed, with the same signature, in >= `mass_failure_min_tests` distinct test methods (data sets
    folded) of >= 2 test classes (`_mass` = (methods, classes), set by RunContext.annotate). Only decides entries that
    would otherwise stay unknown, and never an entry with an owner, board or notes (a fixer may be working on it)."""
    n = rules.get("mass_failure_min_tests")
    n = 5 if n is None else n
    manual = manual or {}
    if not n or not free or any(manual.get(f) for f in ("owner", "board", "notes")):
        return None
    if all(o.get("_mass", (0, 0))[0] >= n and o["_mass"][1] >= 2 for o in free):
        low = min(o["_mass"][0] for o in free)
        return f"commit-wide breakage: >= {low} tests of >= 2 classes fail with the same error in the same job"
    return None


def classify(key, kind, occ, pr_identity="sha", rules=None, manual=None):
    """Decide flaky / real / unknown / infra for one `key#sig` entry. Same rules for every repository.

    flaky = fails, then passes on the same code. Evidence, strongest first:
      - a failure in a run that passed after a re-run (same commit): one is enough;
      - >= 2 failures outside a series, on different commits, >= `recurrence_min_hours` / 24 UTC days apart
        (48 h: the first and the last two calendar days apart or more, e.g. Monday and Wednesday), and at least
        one of them on a maintained branch or on >= `recurrence_min_branches` distinct branches (default 4, 0 = off):
        two PR branches that each broke the test are not a flake; such an entry falls through to mass_reason / unknown.
    A *series* (`o["_series"]` = its length, set by cmd_classify from allruns.jsonl) is the same key#sig failing
    in the same job on >= `series_min_runs` consecutive runs of a branch with no green run in between:
    a branch breakage, never flaky evidence. A failure the same UTC day, the day before or the day after a series
    of the same key#sig on another branch belongs to it (upmerge). Days come from committed dates, never cache/. A non-maintained branch (feature / PR branch, see
    `maintained_branches_regex`) counts as one commit, and a failure seen on one such branch only stays unknown.

    Optional repository rules (scan.json "parser"):
    - `same_commit_rule`: "any" = real when one commit fails in >= 3 jobs; "majority" = only when more
      than half of the failing commits do (a matrix-wide flake can hit 3 jobs of one commit by chance).
    - `single_job_real_commits` + `single_job_real_jobs` (regex on the job name, e.g. "lowest|dev"): real when
      every occurrence is in one matching job, on >= N commits (a lowest/dev-deps job that breaks on every run
      is a dependency break). Not for any job: a sharded suite runs each test in one job only.
    - `mass_failure_min_tests` (default 5, 0 = off): an entry that would end as unknown is real when every
      occurrence is in a job where that many test methods of >= 2 classes failed with the same signature
      (see mass_reason). `manual` = the entry's manual.json fields (owner/board/notes block that rule).
    `pr_identity` is kept for compatibility; every non-maintained branch now counts once."""
    rules = rules or {}
    said = " ".join(o["excerpt"] for o in occ)
    text = f"{key} {said}"
    if kind == "unattributed":
        return "unknown", "failing test not visible in log (re-fetch full log)"
    if kind == "breakage":
        return "real", "known breakage of the environment (scan.json known_breakages)"
    if kind == "deprecation":
        return "real", "deprecation"
    if kind == "notice":
        return "real", NOTICE_REASON
    if kind == "infra":
        return "infra", ("CI infrastructure (composer download), not a test" if key.startswith("INFRA composer")
                         else "CI infrastructure, not a test")
    if kind == "ci-error":  # `##[error]` annotation of a non-test step (static analysis, setup)
        hit = next((why for pat, why in FLAKY_PATTERNS if re.search(pat, text, re.I)), None)
        return ("flaky", hit) if hit else ("real", "CI step error (static analysis / setup), not a test")
    if kind == "retried":
        return "flaky", RETRIED_REASON
    if kind == "setup":
        return "real", "CI step fails outside the test runner (setup / toolchain)"
    # a pass on the same commit outweighs an error text that looks like a code break (an environment's missing class)
    if any(o.get("_rerun") for o in occ):
        return "flaky", "passed on re-run (same commit)"
    for pat, why in REAL_PATTERNS:
        if re.search(pat, said if (pat, why) == DEPRECATION_RULE else text, re.I):
            return "real", why
    in_series = [o.get("_t", 0) for o in occ if o.get("_series")]
    # the same breakage reaches the other branches through upmerges: an isolated failure the same day, the day
    # before or the day after a series of the same key#sig (any branch) belongs to that breakage
    free = [o for o in occ if not o.get("_series")
            and not any(abs(o.get("_t", 0) - t) <= 86400 for t in in_series)]
    if not free:
        return "real", f"branch breakage: fails in {max(o['_series'] for o in occ)} consecutive runs"
    maintained = re.compile(rules.get("maintained_branches_regex") or DEFAULT_MAINTAINED)
    ident = lambda o: o["sha"] if maintained.search(o.get("branch") or "") else ("branch", o.get("branch"))
    per_sha = {}
    for o in free:  # `_attempt`, `_passed_too`: GitLab only (RunContext)
        per_sha.setdefault(o["sha"], set()).update([] if o.get("_passed_too") else [o.get("_attempt") or o["job_id"]])
    max_jobs_same_sha = max(len(v) for v in per_sha.values())
    if rules.get("same_commit_rule") == "majority":
        wide = sum(1 for v in per_sha.values() if len(v) >= 3)
        max_jobs_same_sha = max_jobs_same_sha if wide * 2 > len(per_sha) else min(max_jobs_same_sha, 2)
    if max_jobs_same_sha >= 3:
        return "real", f"fails in {max_jobs_same_sha} jobs of the same commit"
    n_single = rules.get("single_job_real_commits") or 0
    jobs = {o["job"] for o in free}
    if (n_single and len(jobs) == 1 and len(per_sha) >= n_single
            and re.search(rules.get("single_job_real_jobs") or r"(?!)", free[0]["job"])):
        return "real", f"fails in one job ({free[0]['job']}) on {len(per_sha)} commits: dependency/env break"
    free_text = " ".join([key] + [o["excerpt"] for o in free])
    for pat, why in FLAKY_PATTERNS:  # a timing / network signature is flaky evidence on any branch
        if re.search(pat, free_text, re.I):
            return "flaky", why
    mass = mass_reason(free, rules, manual)  # decides only what would otherwise stay unknown
    branches = {o.get("branch") for o in free}
    if len(branches) == 1 and not maintained.search(next(iter(branches)) or ""):
        return ("real", mass) if mass else ("unknown", "seen on one feature/PR branch only (likely caused by that branch)")
    ids = {ident(o) for o in free}
    if len(ids) >= 2:
        times = sorted(o.get("_t", 0) for o in free)
        days = round((times[-1] - times[0]) / 86400)
        if days * 24 >= (rules.get("recurrence_min_hours") or 48):
            min_br = rules.get("recurrence_min_branches")
            min_br = 4 if min_br is None else min_br
            if (not min_br or len(branches) >= min_br
                    or any(maintained.search(o.get("branch") or "") for o in free)):
                return "flaky", f"fails intermittently on {len(ids)} unrelated commits over {days} days"
            return ("real", mass) if mass else (
                "unknown", f"fails on {len(ids)} commits over {days} days, only on feature/PR branches "
                           f"({len(branches)} branches, fewer than {min_br}): breakage or flake?")
        return ("real", mass) if mass else (
            "unknown", f"fails on {len(ids)} commits within {days} day{'' if days == 1 else 's'} (breakage or flake?)")
    return ("real", mass) if mass else ("unknown", "single occurrence, no flaky signature")


def migrate_legacy(old):
    """Old backlogs were keyed by test key only; split them into `key#sig` entries.
    Every signature split from a legacy entry inherits its manual fields."""
    out = {}
    for oid in sorted(old):
        e = old[oid]
        if e.get("id") == oid and "#" in oid:
            out[oid] = e
            continue
        bysig = {}
        for o in e.get("occurrences", []):
            bysig.setdefault(sig_of(e["kind"], o.get("excerpt", "")), []).append(o)
        if not bysig:
            bysig[sig_of(e["kind"], "")] = []
        for sg in sorted(bysig):
            nid = f"{e['key']}#{sg}"
            prev = out.get(nid)
            occ = bysig[sg] + (prev["occurrences"] if prev else [])
            out[nid] = {**e, "id": nid, "sig": sg, "occurrences": occ}
    return out


class Git:
    """Read-only git queries on a clone, cached; None when a commit or a branch is unknown to the clone."""
    def __init__(self, repo):
        self.repo, self.cache = repo, {}
        self.shallow = (self._out("rev-parse", "--is-shallow-repository") or "").strip() == "true"

    def _out(self, *argv):
        if argv not in self.cache:
            r = subprocess.run(["git", "-C", self.repo, *argv], capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.cache[argv] = r.stdout if r.returncode == 0 else None
        return self.cache[argv]

    def must(self, *argv, none=None):
        """The output of a git command that has to work: any failure stops the script with git's message, where _out gives None.
        `none`: the exit code that means "nothing found" (1 for grep), then "". Two failures leave the exit code alone: grep goes on
        past a file it cannot read, and for-each-ref past a broken branch. Paths and text come as they are, whatever the
        user's git settings."""
        if ("must", *argv) not in self.cache:
            r = subprocess.run(["git", "-C", self.repo, "-c", "core.quotePath=false", "-c", "color.ui=false", *argv], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env={**os.environ, "LC_ALL": "C"})
            silent = r"^(?:error|fatal): " if argv[0] == "grep" else r"^warning: ignoring broken ref "
            if r.returncode not in (0, none) or re.search(silent, r.stderr, re.M):
                sys.exit(f"{self.repo}: git {argv[0]} failed, so nothing can be said: {' '.join(r.stderr.split())[:300] or f'exit code {r.returncode}'}")
            self.cache[("must", *argv)] = r.stdout
        return self.cache[("must", *argv)]

    def content(self, commit, path):
        """The text of a file at `commit`, None when the commit has no such file. One it has and git cannot read stops the script
        (a clone with --filter=blob:none, with no network)."""
        text = self._out("show", f"{commit}:{path}")
        if text is None and re.search(r"^\d+ blob ", self.must("ls-tree", commit, "--", path)):  # a submodule is no file
            self.must("show", f"{commit}:{path}")
        return text

    def knows(self, commit):
        return self._out("rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}") is not None

    def is_ancestor(self, a, b):
        """None when it cannot be told: an unknown commit, or a "no" of a shallow clone, whose history stops short."""
        if (a, b) not in self.cache:
            r = subprocess.run(["git", "-C", self.repo, "merge-base", "--is-ancestor", a, b], capture_output=True)
            self.cache[(a, b)] = {0: True, 1: None if self.shallow else False}.get(r.returncode)
        return self.cache[(a, b)]

    def tip_at(self, ref, when):
        """The last commit of the first-parent history of `ref` dated `when` (ISO) or before; None when there is none."""
        out = self._out("rev-list", "-1", "--first-parent", f"--before={when}", ref)
        return out.strip() or None if out else None

    def branch_ref(self, name):
        """The first of upstream/<name>, origin/<name>, <name> the clone knows."""
        return next((ref for ref in (f"upstream/{name}", f"origin/{name}", name)
                     if self._out("rev-parse", "--verify", "--quiet", ref + "^{commit}") is not None), None)

    def merge_base(self, a, b):
        out = self._out("merge-base", a, b)
        return out.strip() if out else None

    def fork_point(self, ref, sha):
        """(base, merge): the merge-base of `sha` and the branch `ref`, and None; when `ref` already holds `sha`, the
        merge-base with `ref` just before the merge commit that brought `sha` in (a binary search of the first-parent
        history), and that merge. (None, None) when there is none: `sha` is itself on the first-parent history; or when a
        shallow clone cannot tell."""
        if self.shallow:
            return None, None
        if not self.is_ancestor(sha, ref):
            return self.merge_base(ref, sha), None
        line = (self._out("rev-list", "--first-parent", ref) or "").split()  # newest first
        lo, hi = 0, len(line)  # line[lo] holds sha, line[hi] does not
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if self.is_ancestor(sha, line[mid]) else (lo, mid)
        if hi == len(line) or line[lo].startswith(sha):
            return None, None
        return self.merge_base(line[hi], sha), line[lo]

    def changed_files(self, a, b):
        out = self._out("diff", "--name-only", a, b)
        return None if out is None else set(out.splitlines())


def after_merge(created, merged_at):
    """Is a run created at `created` (ISO, or a bare date) later than `merged_at` (ISO, or a bare date)? With a bare date
    on either side only a later day counts: a run of the merge day may predate the merge."""
    if len(merged_at) <= 10 or created.endswith("T00:00:00Z") or len(created) <= 10:
        return created[:10] > merged_at[:10]
    return created[:19] > merged_at[:19]


def is_cleared(fixed_by, o):
    """Is this occurrence, on a branch the fix does not reach or on code that holds it, a failure of something else, as
    fixed_by.cleared {branch: {"until": day, "why": text}} says? Only up to that day: a later one raises the alarm again."""
    c = ((fixed_by or {}).get("cleared") or {}).get(o.get("base") or o["branch"])
    return bool(c) and (o.get("date") or "9")[:10] <= c["until"]


# Minutes before and after the start of a run. Measured on 752 runs of symfony/symfony whose base commit is known: the tip
# 120 minutes before was not in that base for 9 (GitHub had not merged again since), 30 minutes before for 24; the tip at the
# start held that base every time. Left apart: 4 runs of a pull request moved to another base branch since.
TIP_BEFORE_MIN, TIP_AFTER_MIN = 120, 30


def holds_fix(git, commits, o, tested="", created=""):
    """Did the code this failure ran on hold every commit of `commits`? None when it cannot be told. GitHub tests a pull request
    merged into its base (a GitLab merge request pipeline tests its head, unless the project says otherwise: the head decides): its head, or the base commit of that merge, holds each fix. `tested`: that base commit
    (runs.jsonl `onto`); without it, the tip of the base branch when the run was `created`: the fix is held when the tip
    TIP_BEFORE_MIN before holds it, not held when the tip TIP_AFTER_MIN after does not, else unknown."""
    import datetime as dt
    points = [(o["sha"], o["sha"])]  # (holds it if this one does, does not if that one does not)
    if tested:
        points = [*points, (tested, tested)]
    elif o.get("event") == "pull_request":
        if not o.get("base"):
            points.append((None, None))
        else:
            ref, day = git.branch_ref(o["base"]), re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", created or "")
            if not ref or not day:
                points.append((None, None))
            else:
                at = dt.datetime.fromisoformat(day.group(0))
                points.append(tuple(git.tip_at(ref, f"{(at + dt.timedelta(minutes=m)).isoformat()}Z")
                                    for m in (-TIP_BEFORE_MIN, TIP_AFTER_MIN)))
    known = []
    for c in commits:
        if any(yes and git.is_ancestor(c, yes) for yes, _ in points):
            known.append(True)
        else:  # the last point decides a "no": the upstream commits of a head are in the base it is merged into
            no = points[-1][1]
            known.append(False if no and git.is_ancestor(c, no) is False else None)
    return False if False in known else None if None in known else True


def fix_check(entry, git, prev_check, base_branch="", created=None, onto=None, unsure=None):
    """Compare each occurrence with fixed_by.commits {branch: sha}.
    Those is_cleared left out of both:
    open_branches: occurrences on a branch below every fix branch (the fix never reaches it).
    regressed: occurrences whose code already contains the fix (holds_fix, with `onto` {run id: base commit tested}; needs
    --repo; kept from the previous run otherwise, so `all` without --repo stays deterministic). One the clone cannot tell
    keeps its previous result; it joins the set `unsure`, (run id, job id), when that says nothing.
    No commit recorded but fixed_by.merged_at set: regressed = push runs on scan.json `base_branch` created after the
    merge (`created`: run id -> allruns.jsonl created_at, else the occurrence's date), with or without --repo."""
    fb = entry.get("fixed_by") or {}
    commits = fb.get("commits") or {}
    if not commits:
        if not (fb.get("merged_at") and base_branch):
            return {}
        created = created or {}
        runs = sorted({o["run_id"] for o in entry["occurrences"] if o.get("branch") == base_branch and not o.get("base")
                       and after_merge(created.get(o["run_id"]) or o.get("date") or "", fb["merged_at"])})
        return {"open_branches": [], "regressed_runs": runs} if runs else {}
    open_b, regressed, cleared = set(), set(), set()
    for o in entry["occurrences"]:
        if is_cleared(fb, o):
            cleared.add(o["run_id"])
            continue
        relevant = [c for b, c in sorted(commits.items()) if branch_version(b) <= branch_version(o.get("base") or o["branch"])]
        if not relevant:
            open_b.add(o.get("base") or o["branch"])
        elif git:
            held = holds_fix(git, relevant, o, (onto or {}).get(o["run_id"]), (created or {}).get(o["run_id"]))
            # contains every recorded fix commit: a regression (record a re-fix with --fix-commit to close it)
            if held or held is None and o["run_id"] in (prev_check.get("regressed_runs") or []):
                regressed.add(o["run_id"])
            elif held is None and unsure is not None:
                unsure.add((o["run_id"], o["job_id"]))
    check = {"open_branches": sorted(open_b)}
    check["regressed_runs"] = sorted(regressed) if git else [x for x in prev_check.get("regressed_runs") or [] if x not in cleared]
    return check


def unknown_fix_commits(backlog, git):
    """{(branch, commit): ids of the entries it is recorded on} of the fix commits (fixed_by.commits) the clone does not know."""
    out = {}
    for eid in sorted(backlog):
        for b, c in ((backlog[eid].get("fixed_by") or {}).get("commits") or {}).items():
            if not git.knows(c):
                out.setdefault((b, c), []).append(eid)
    return out


SUGGEST_RULES = ("T", "D")


def suggest_scope(e, maintained):
    """Does the entry get suggested verdicts: status new, class unknown (override included), kind test, every failure
    on one branch that `maintained` (compiled maintained_branches_regex) does not match?"""
    branches = {o.get("branch") or "" for o in e["occurrences"]}
    return ((e.get("status") or "new") == "new" and (e.get("classification_override") or e["classification"]) == "unknown"
            and e["kind"] == "test" and len(branches) == 1 and not maintained.search(next(iter(branches))))


def suggest_t(e, git, base_branch, maintained):
    """Rule T, "the branch changes this test file": for every failure, `git diff --name-only` from the merge-base of its
    base and its commit (for a merged branch, the base just before the merge: Git.fork_point) lists the test's file.
    The base is the PR's when it is a maintained branch, else scan.json `base_branch`, else the PR's whatever it is.
    {rule, evidence, verified (the commits checked)} when it holds; None when it does not or cannot be checked."""
    tp = test_file(e)
    if not tp or not git:
        return None
    seen = {}
    for o in sorted(e["occurrences"], key=lambda o: (o["sha"], o.get("base") or "")):
        base = o.get("base")
        if base_branch and not (base and maintained.search(base)):
            base = base_branch  # a step PR into a project branch counts the project's changes too
        if not base:
            return None
        if (o["sha"], base) in seen:
            continue
        ref = git.branch_ref(base)
        mb, merge = git.fork_point(ref, o["sha"]) if ref else (None, None)
        files = git.changed_files(mb, o["sha"]) if mb else None
        if not files or not any(f == tp or f.endswith("/" + tp) for f in files):
            return None
        seen[(o["sha"], base)] = f"merge-base {mb[:10]} with {base}" + (f" before its merge {merge[:10]}" if merge else "")
    return {"rule": "T", "evidence": f"{tp} changed by every failing commit since its merge-base: " + ", ".join(
                f"{sha} ({how})" for (sha, _), how in seen.items()),
            "verified": sorted({sha for sha, _ in seen})}


def suggest_d(occurrences, patterns):
    """Rule D, "deterministic code error": every failure's excerpt matches one of `patterns` ([regex, label]).
    {rule, evidence} or None."""
    hits = {}
    for o in occurrences:
        hit = next(((label, m.group(0)) for pat, label in patterns
                    for m in [re.search(pat, o.get("excerpt") or "")] if m), None)
        if not hit:
            return None
        hits.setdefault(hit[0], hit[1])
    return {"rule": "D", "evidence": "engine error in every failure: " + "; ".join(
        f"{label} (`{text[:80]}`)" for label, text in sorted(hits.items()))} if hits else None


def suggestions(e, git, stored, base_branch, patterns, maintained):
    """(shown, kept): the suggested verdicts of an entry, rules T then D, and rule T's result to keep in manual.json
    `suggested`. T is computed with a clone only, again when a failure's commit is not among its verified ones;
    without a clone the stored result is kept and shown when it covers every failure. D is computed every time."""
    if not suggest_scope(e, maintained):
        return [], None
    shas = {o["sha"] for o in e["occurrences"]}
    covered = lambda t: bool(t) and shas <= set(t.get("verified") or [])
    kept = stored if covered(stored) or not git else suggest_t(e, git, base_branch, maintained)
    shown = [{"rule": "T", "evidence": kept["evidence"]}] if covered(kept) else []
    d = suggest_d(e["occurrences"], patterns)
    return shown + ([d] if d else []), kept or None


def method_of(key):
    """Test method of a key, data set folded (`Class::m@set` -> `Class::m`); other keys are returned unchanged."""
    if "::" in key:
        c, m = key.split("::", 1)
        return f"{c}::{m.split('@', 1)[0]}"
    return key


def class_of(key):
    """Test class (PHPUnit) or spec file (`<package>/<file> › ...`) of a key; other keys are their own class."""
    return key.split("::", 1)[0] if "::" in key else key.split(" › ", 1)[0]


class RunContext:
    """Per-occurrence facts for classify(), computed on the fly (never stored):
    _rerun  - the run passed after a re-run (runs.jsonl conclusion "success"), or the job did (GitLab, passed_ids);
    _attempt, _passed_too - GitLab only: what counts as one job of a commit (two attempts of a job are one), and whether
              the same commit has a pipeline of this variant with no failed test job: a commit runs in many pipelines there;
    _series - length of the run of consecutive failures of this key#sig in this job on this branch
              (0 if shorter than `series_min_runs`), from allruns.jsonl (green runs included);
    _t      - the run's UTC day (epoch of its midnight), from allruns.jsonl created_at else the runs.jsonl date, for
              the upmerge and recurrence rules; the series order keeps created_at.
    `neutral`: runs that tell nothing about a key (broken_runs): never a pass that breaks a series."""

    def __init__(self, failures, neutral, ledger, allruns):
        import datetime as dt
        self.min_runs = CFG.get("series_min_runs") or 3
        self.neutral = set(neutral)
        self.passed = passed_ids(ledger, allruns)
        self.green_after_rerun = {rid for rid, r in ledger.items() if r.get("conclusion") == "success"} if on_gitlab() else self.passed
        self.passed_variants = {(r.get("sha"), r.get("workflow")) for rid, r in allruns.items()
                                if r.get("conclusion") == "success" and rid not in ledger} if on_gitlab() else set()
        self.unsure_jobs = {}  # run_id -> job names stopped by a non-test failure (fatal, timeout, unattributed...)
        for fields, jobs in failures:
            if fields["kind"] not in ("test", "notice"):  # a notice does not stop the job's tests
                for job in jobs:
                    self.unsure_jobs.setdefault(job["run_id"], set()).add(job["job"])
        # committed dates only (never cache/): allruns.jsonl created_at, else the runs.jsonl date
        self.created = {}
        for rid, r in allruns.items():
            self.created[rid] = r.get("created_at") or ""
        for rid in ledger:
            self.created.setdefault(rid, (ledger[rid].get("date") or "") + "T00:00:00Z")
        self.epoch = {}  # the run's UTC day, as the epoch of its midnight
        for rid, c in self.created.items():
            try:
                self.epoch[rid] = dt.datetime.strptime(c[:10], "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp()
            except ValueError:
                self.epoch[rid] = 0
        # sequences of runs per (workflow, branch), oldest first; only pairs listed in allruns.jsonl
        seq = {}
        for rid, r in allruns.items():
            if r.get("conclusion") in ("success", "failure"):
                seq.setdefault((r["workflow"], r["branch"]), []).append(rid)
        for rid, r in ledger.items():  # failed runs fetched but missing from the listing
            if (r.get("workflow"), r.get("branch")) in seq and rid not in allruns:
                seq[(r["workflow"], r["branch"])].append(rid)
        self.seq = {k: sorted(set(v), key=lambda x: (self.created.get(x, ""), x)) for k, v in seq.items()}
        self.pos = {k: {rid: i for i, rid in enumerate(v)} for k, v in self.seq.items()}
        self.ledger, self.allruns, self._ok = ledger, allruns, {}
        self.missing = {}  # (workflow, branch) with no allruns.jsonl row -> its occurrences
        # commit-wide breakage: (job_id, sig) -> distinct test methods (data sets folded) and test classes
        meth, klass = {}, {}
        for fields, jobs in failures:
            if fields["kind"] in ("unattributed", "infra"):
                continue
            sig, method, class_ = entry_id(fields).rsplit("#", 1)[1], method_of(fields["key"]), class_of(fields["key"])
            for job in jobs:
                meth.setdefault((job["job_id"], sig), set()).add(method)
                klass.setdefault((job["job_id"], sig), set()).add(class_)
        self.mass = {jk: (len(meth[jk]), len(klass[jk])) for jk in meth}

    def ok_prefix(self, pair, job):
        """prefix[i] = number of runs before i where the tests of `job` ran and the key surely passed: a green run
        (not a re-run), or a fetched failed run where `job` passed or failed on other tests only. A job stopped by a
        non-test failure, or a failed run whose logs were not fetched, is neutral. job None (series_any_job): every
        job of the run must have stopped on test failures only."""
        key = (pair, job)
        if key not in self._ok:
            pre, n = [0], 0
            for rid in self.seq[pair]:
                concl = (self.allruns.get(rid) or self.ledger.get(rid) or {}).get("conclusion")
                passed = concl == "success" and rid not in self.green_after_rerun or (
                    rid in self.ledger and concl != "success" and (
                        not self.unsure_jobs.get(rid) if job is None else job not in self.unsure_jobs.get(rid, set())))
                n += 1 if passed and rid not in self.neutral else 0
                pre.append(n)
            self._ok[key] = pre
        return self._ok[key]

    def annotate(self, occurrences, sig=None):
        out = [dict(o) for o in occurrences]
        groups = {}
        for o in out:
            o["_mass"] = self.mass.get((o["job_id"], sig), (0, 0))
            o["_rerun"] = passed_on_rerun(o, self.passed)
            if on_gitlab():
                o["_attempt"] = (o["run_id"], o.get("job"))
                o["_passed_too"] = (o.get("sha"), o.get("workflow")) in self.passed_variants
            o["_t"] = self.epoch.get(o["run_id"], 0)
            o["_series"] = 0
            job = None if CFG.get("series_any_job") else o.get("job")
            groups.setdefault(((o.get("workflow"), o.get("branch")), job), []).append(o)
        for (pair, job), os_ in groups.items():
            if pair not in self.seq:
                self.missing.setdefault(pair, []).extend(os_)
                continue
            pos, pre = self.pos[pair], self.ok_prefix(pair, job)
            os_ = sorted((o for o in os_ if o["run_id"] in pos), key=lambda o: pos[o["run_id"]])
            run = [os_[0]] if os_ else []
            for prev, cur in zip(os_, os_[1:]):
                # two failed jobs of one run may have the same name (a matrix whose name leaves a dimension out)
                if cur["run_id"] == prev["run_id"] or pre[pos[cur["run_id"]]] - pre[pos[prev["run_id"]] + 1] == 0:
                    run.append(cur)
                    continue
                self._close(run)
                run = [cur]
            self._close(run)
        return out

    def _close(self, run):
        if len({o["run_id"] for o in run}) >= self.min_runs:
            for o in run:
                o["_series"] = len({x["run_id"] for x in run})


def manual_of(e):
    """The manual part of a backlog entry, as stored in manual.json: only fields that differ from their default."""
    skip = set(INHERIT_FIELDS) if e.get("inherited_from") else set()
    m = {f: e[f] for f in MANUAL_KEYS if f in e and f not in skip and e[f] != MANUAL_KEY_DEFAULTS.get(f, "")}
    regressed = (e.get("fix_check") or {}).get("regressed_runs")
    if regressed and (e.get("fixed_by") or {}).get("commits"):  # date-fallback runs are recomputed by every classify
        m["regressed_runs"] = regressed
    if e.get("suggest_check"):
        m["suggested"] = e["suggest_check"]
    return m


def save_manual(args, backlog):
    """Write the manual fields of every backlog entry to manual.json (entries that only manual.json knows are kept)."""
    manual = jload(p(args, "manual.json"), {}) or {}
    for eid, e in backlog.items():
        m = manual_of(e)
        if m:
            manual[eid] = m
        else:
            manual.pop(eid, None)
    jdump(p(args, "manual.json"), manual)


def known_breakages(failures, scan, passed):
    """(failures, {key of a rule: ids of the entries it covers whole}): the failures (`covers`: key and signature it had) with the ones scan.json `known_breakages` explains given its key: [{"message": regex, "job": regex,
    "branch": regex of the whole target branch (the run's own when it has none), "label"}]. With a `message`: a failed test
    whose excerpt matches it, so that an environment that fails a thousand tests gives one entry; `job` and `branch` are
    optional. Without: a job that names no test, both required. `"kind"`: "breakage" (the default, class real: fails every
    time, never a job that an attempt passed) or "infra" (class infra: an environment that fails now and then, jobs that
    passed on a re-run included). `"since"`, `"until"` (days, inclusive, of the run): a break that was mended, so that the same
    message later is not taken for it. failures.jsonl keeps the record as parsed, so a rule removed gives it back."""
    rules = scan.get("known_breakages") or []
    kinds = {"breakage": "BREAKAGE", "infra": "INFRA"}
    bad = sorted({str(b["kind"]) for b in rules if b.get("kind", "breakage") not in kinds})
    if bad:
        raise SystemExit(f"scan.json known_breakages: unknown kind {', '.join(bad)}: {' or '.join(kinds)}")
    days = [str(b[k]) for b in rules for k in ("since", "until") if k in b]
    if not all(re.fullmatch(r"\d{4}-\d\d-\d\d", d) for d in days):
        raise SystemExit(f"scan.json known_breakages: since and until are days, YYYY-MM-DD: {', '.join(days)}")

    def explains(b, fields, job):
        if ("since" in b or "until" in b) and not b.get("since", "") <= (job.get("date") or "")[:10] <= b.get("until", "9"):
            return False
        where, branch = (b.get("job", ""), b.get("branch", ".*")) if b.get("message") else (b["job"], b["branch"])
        return bool(re.search(where, job["job"]) and re.fullmatch(branch, job.get("base") or job.get("branch") or "")
                    and (b.get("kind") == "infra" or not passed_on_rerun(job, passed)))
    out, covered = [], {}
    for fields, jobs in failures:
        near = [b for b in rules if (fields["kind"] == "test" and re.search(b["message"], fields.get("excerpt") or "") if b.get("message")
                                     else fields["kind"] == "unattributed")]
        by_rule = {}
        for job in jobs:
            by_rule.setdefault(next((n for n, b in enumerate(near) if explains(b, fields, job)), None), []).append(job)
        for n, some in by_rule.items():
            if n is None:
                out.append((fields, some))
                continue
            kind = near[n].get("kind", "breakage")
            key = f"{kinds[kind]} {near[n]['label']}"
            out.append(({**fields, "key": key, "kind": kind, "sig": sig_of(kind, ""), "covers": [fields["key"], fields.get("sig") or ""]}, some))
            covered.setdefault(key, set()).add(entry_id(fields))
    left = {entry_id(fields) for fields, _ in out}
    return out, {key: ids - left for key, ids in covered.items()}


def cmd_classify(args):
    """failures.jsonl + manual.json -> out/backlog.json (+ manual.json: regressed status). No previous backlog is read."""
    failures = load_grouped(args)
    manual = jload(p(args, "manual.json"), {}) or {}
    git = Git(args.repo) if getattr(args, "repo", None) else None
    scan = jload(p(args, "scan.json"), {}) or {}
    ledger, allruns = load_ledger(args), load_allruns(args)
    passed = passed_ids(ledger, allruns)
    hidden = {}
    if scan.get("known_breakages"):
        failures, covered = known_breakages(failures, scan, passed)
        hidden = {key: ruled for key, ids in covered.items() if (ruled := {i for i in ids if has_decision(manual.get(i, {}))})}
        for key, ids in sorted(hidden.items()):
            print(f"warning: the known breakage `{key}` covers {len(ids)} entries that have a decision (kept in manual.json, "
                  f"shown nowhere): {', '.join(sorted(ids)[:3])}", file=sys.stderr)
    maintained = re.compile(CFG.get("maintained_branches_regex") or DEFAULT_MAINTAINED)
    limit = int(scan.get("broken_run_max_entries", BROKEN_RUN_MAX_ENTRIES) or 0)
    broken = broken_runs(failures, limit, maintained, passed)
    groups, left_out, n_left = {}, set(), 0
    infra = {f"INFRA {b['label']}" for b in scan.get("known_breakages") or [] if b.get("kind") == "infra"}
    for fields, jobs in failures:
        # of a run left out, what does not come from its breakage stays: a job that passed on its own retry (GitLab), and
        # the environment's failures that a rule names
        kept = jobs if fields["key"] in infra else [job for job in jobs if job["run_id"] not in broken or passed_on_rerun(job, passed)]
        if kept:
            groups.setdefault(entry_id(fields), []).append((fields, kept))
        if len(kept) < len(jobs):
            left_out.add(entry_id(fields))
            n_left += len(jobs) - len(kept)
    left_out -= set(groups)  # entries that failed in broken runs only
    ctx = RunContext(failures, broken, ledger, allruns)
    listed = {rid: r.get("created_at") or "" for rid, r in allruns.items()}  # not ctx.created: no cache/
    onto = {rid: r["onto"] for rid, r in ledger.items() if r.get("onto")}
    unsure, no_commit = set(), 0
    if git and git.shallow:
        print(f"warning: {args.repo} is a shallow clone: a failure is never cleared of being a regression, and rule T is off "
              "(git fetch --unshallow)", file=sys.stderr)
    sib = sibling_dir(args)
    sib_manual = (jload(os.path.join(sib, "manual.json"), {}) or {}) if sib else {}
    patterns = SUGGEST_REAL_PATTERNS + [tuple(x) for x in scan.get("suggest_real_patterns") or []]
    backlog = {}
    for eid in with_progress("classify: entries", sorted(groups)):
        m = manual.get(eid, {})
        merged = {}
        first = sorted(groups[eid], key=lambda x: (x[0].get("covers", []), x[1][0]["run_id"], x[1][0]["job_id"]))
        for fields, jobs in groups[eid]:
            for job in jobs:
                merged[(job["run_id"], job["job_id"])] = {**{k: job[k] for k in JOB_FIELDS + RUN_FIELDS if k in job},
                                                          **({"excerpt": fields["excerpt"]} if "excerpt" in fields else {})}
        occurrences = [merged[k] for k in sorted(merged)]
        kind = first[0][0]["kind"]
        key, sg = eid.rsplit("#", 1)
        cls, why = classify(key, kind, ctx.annotate(occurrences, sg), CFG.get("pr_commit_identity", "sha"), CFG, m)
        entry = {
            "id": eid, "key": key, "sig": sg, "kind": kind,
            "component": next((fields["component"] for fields, _ in first if fields.get("component")), None),
            "classification": cls, "reason": why,
            "occurrences": occurrences,
            "links": m.get("links", []),
        }
        if m.get("links_searched"):
            entry["links_searched"] = m["links_searched"]
        for f in MANUAL_FIELDS:
            entry[f] = m.get(f, MANUAL_DEFAULTS.get(f, ""))
        if sib and not has_decision(m) and has_decision(sib_manual.get(eid, {})):
            for f in INHERIT_FIELDS:
                entry[f] = sib_manual[eid].get(f, MANUAL_DEFAULTS.get(f, ""))
            entry["inherited_from"] = os.path.basename(sib)
        entry["fix_check"] = fix_check(entry, git, {"regressed_runs": m.get("regressed_runs", [])},
                                       scan.get("base_branch") or "", listed, onto, unsure)
        fb = entry["fixed_by"] or {}
        if entry["status"] == "fixed" and not fb.get("commits") and not (fb.get("merged_at") and scan.get("base_branch")):
            no_commit += 1
        if entry["fix_check"].get("regressed_runs"):
            entry["status"] = "regressed"
        shown, kept = suggestions(entry, git, m.get("suggested"), scan.get("base_branch") or "", patterns, maintained)
        if shown:
            entry["suggested"] = shown
        if kept:
            entry["suggest_check"] = kept
        backlog[eid] = entry
    orphans = sorted(set(manual) - set(backlog) - left_out - set().union(*hidden.values()))
    if orphans:
        print(f"warning: {len(orphans)} manual.json ids have no failures.jsonl record (kept in manual.json): "
              f"{', '.join(orphans[:5])}", file=sys.stderr)
    keep = getattr(args, "keep_inputs", False)
    if not keep:
        save_manual(args, backlog)
    jdump(outp(args, "backlog.json"), backlog)
    series = red_series(backlog, ledger, allruns, maintained, tuple(scan.get("out_of_scope_branches", [])))
    jdump(outp(args, "alerts.json"), mass_alerts(failures, ledger, allruns, maintained)
          + step_alerts(backlog, ledger, allruns) + red_leads(backlog, series, scan.get("until") or ""))
    runs = {}
    for job in (job for _, jobs in failures for job in jobs):
        if job["run_id"] in broken and job["run_id"] not in runs:
            runs[job["run_id"]] = {"run_id": job["run_id"], "branch": job.get("branch") or "", "event": job.get("event") or "",
                                   "date": job.get("date") or "", "entries": broken[job["run_id"]]}
    jdump(outp(args, "broken_runs.json"), {"limit": limit, "entries_left_out": len(left_out),
                                           "records_left_out": n_left,
                                           "runs": [runs[rid] for rid in sorted(runs)]})
    if not keep:  # no STAMP for an unsaved manual.json: the next reader classifies again and saves it
        write_stamp(args)
    c = {}
    for e in backlog.values():
        k = e.get("classification_override") or e.get("classification")
        c[k] = c.get(k, 0) + 1
    print(f"backlog: {len(backlog)} entries {dict(sorted(c.items()))}", file=sys.stderr)
    if git and (unsure or no_commit):
        print(f"fix check: {len(unsure)} job failures that the clone cannot place before or after a fix; {no_commit} fixed entries name no "
              "commit, so nothing checks them (backfill --repo)", file=sys.stderr)
    unknown = unknown_fix_commits(backlog, git) if git else {}
    if unknown:
        print(f"fix check: {len(unknown)} recorded fix commits that {args.repo} does not know, so they check nothing (a wrong commit, "
              "a branch that is not fetched, or one older than a shallow clone): " + "; ".join(f"{c} ({b}) of {ids[0]}" + (f" and {len(ids) - 1} more" if ids[1:] else "")
                                                           for (b, c), ids in sorted(unknown.items())), file=sys.stderr)
    if broken:
        kept_ = len(left_out & set(manual))
        print(f"broken runs: {len(broken)} runs with more than {limit} entries on a branch that is not maintained "
              f"(scan.json broken_run_max_entries) left out of the backlog: {len(left_out)} entries failed only there"
              + (f", {kept_} of them in manual.json (kept)" if kept_ else "") + " (out/broken_runs.json)", file=sys.stderr)
    warning = missing_pairs_warning(ctx.missing, scan.get("out_of_scope_branches") or [])
    if warning:
        print(warning, file=sys.stderr)


def missing_pairs_warning(missing, skip):
    """The classify warning for workflow/branch pairs with no allruns.jsonl row ((workflow, branch) -> occurrences),
    by cause: runs the listing lacks (the window to list again), or out-of-scope branches, never listed. None if none."""
    if not missing:
        return None
    scoped = {pair: os_ for pair, os_ in missing.items()
              if not all(out_of_scope(skip, o["branch"], o.get("base")) for o in os_)}
    parts = []
    if scoped:
        days = sorted(o["date"][:10] for os_ in scoped.values() for o in os_ if o.get("date"))
        window = f"--since {days[0]} --until {days[-1]}" if days else "over their dates"
        parts.append(f"{len(scoped)} with runs allruns.jsonl does not list (run `collect --all-runs {window}`)")
    if len(missing) > len(scoped):
        parts.append(f"{len(missing) - len(scoped)} on out_of_scope_branches only, which collect --all-runs skips")
    return (f"warning: no allruns.jsonl data for {len(missing)} workflow/branch pairs: series detection off there: "
            + "; ".join(parts))


# ---------------------------------------------------------------- link (search)
def search_terms(entry):
    key = entry["key"]
    # the first Class::method: a data set may itself hold `::` (`m@Foo::BAR (#3)`), and a FATAL or CI-ERROR key is a
    # message that names one anywhere (`FATAL Declaration of A\Mock@anonymous::query(string $sql`) or holds a bare `::`
    m = re.search(r"(?:([\w\\]+)(?:@anonymous|>)?|\?)::(\w+)", key)  # `?::testX`: class unknown; `It<A\B>::current`
    if m:
        return [m.group(2)] + ([m.group(1).rsplit("\\", 1)[-1]] if m.group(1) else [])
    if key.startswith("FATAL "):  # file name + first significant word of the message
        base = key.split(" ", 1)[1].rsplit("/", 1)[-1].replace(".php", "")
        word = next((w for w in re.findall(r"[A-Za-z]{4,}", entry["occurrences"][0]["excerpt"])
                     if w.lower() not in ("class", "fatal", "error", "cannot")), "")
        return [f"{base} {word}".strip()]
    if key.startswith("TIMEOUT "):  # component names are too generic; search CI timeouts (on Windows when only there)
        windows = all("windows" in o.get("workflow", "") for o in entry.get("occurrences", [])) and entry.get("occurrences")
        return [f'"{key.split("/")[-1]}" timeout' + (" windows" if windows else "")]
    return []  # UNATTRIBUTED: nothing to search until the full log is fetched


SEARCH_RESERVE = 12  # search calls left in the minute under which `link` spaces its own: other scans search with the same token
SEARCH_FLOOR = 2.1  # seconds between two search calls: the authenticated search API allows 30 per minute


class Pacer:
    """Spaces the `search/issues` calls from GitHub's answer to the previous one (`x-ratelimit-remaining` and
    `x-ratelimit-reset`): no wait while more than SEARCH_RESERVE calls are left, then the time left in the rate-limit window
    spread over them, never less than `floor` seconds (a `floor` given, `--sleep`, holds at all times); no call left = wait for the reset. The quota is per user, so another process searching with the same token
    slows this one down instead of making it hit the limit. `clock` and `sleep` are replaced by the selftest."""

    def __init__(self, floor=None, clock=time.time, sleep=time.sleep):
        self.floor, self.free, self.clock, self.sleep = SEARCH_FLOOR if floor is None else floor, floor is None, clock, sleep
        self.next_at, self.slept = 0.0, 0.0

    def wait(self):
        d = self.next_at - self.clock()
        if d > 0:
            self.sleep(d)
            self.slept += d

    def update(self, headers):
        now, gap = self.clock(), self.floor
        try:
            remaining, reset = int(headers["x-ratelimit-remaining"]), float(headers["x-ratelimit-reset"])
        except (KeyError, TypeError, ValueError):
            remaining = None
        if remaining is not None:
            left = max(0.0, reset - now)
            gap = (0 if self.free else gap) if remaining > SEARCH_RESERVE else max(gap, left + 1 if remaining <= 0 else left / remaining)
        self.next_at = now + gap


def gh_search(q, per_page=20):
    """One `search/issues` call -> (items as cached in the search cache, lower-case response headers)."""
    out = gh("-i", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", f"per_page={per_page}")
    head, body = (re.split(r"\r?\n\r?\n", out, maxsplit=1) + [""])[:2]
    headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in head.splitlines()[1:])}
    items = [{"number": it["number"], "title": it["title"], "state": it["state"], "created_at": it["created_at"],
              "pr": it.get("pull_request") is not None} for it in (json.loads(body or "{}").get("items") or [])]
    return items, headers


def search_cache_file(d, q):
    return os.path.join(d, re.sub(r"[^\w.-]+", "_", q) + ".json")


def search_cache_dirs(args):
    """Search cache directories, the shared one first (the only one written): <flaky-scan>/.cache/search/<owner>_<repo>/
    (git-ignored, one per repository, so sibling state dirs of a repository share it), then the older per-dir caches
    <dir>/cache/search/ of this state dir and of the other state dirs of the same repository (read only)."""
    parent = os.path.dirname(os.path.abspath(args.dir))
    shared = os.path.join(parent, ".cache", "search", re.sub(r"[^\w.-]+", "_", REPO))
    own = os.path.abspath(args.dir)
    siblings = sorted(os.path.join(parent, n) for n in os.listdir(parent)
                      if os.path.join(parent, n) != own and os.path.isfile(os.path.join(parent, n, "scan.json"))
                      and ((jload(os.path.join(parent, n, "scan.json"), {}) or {}).get("repo", DEFAULT_REPO) == REPO))
    return [shared] + [os.path.join(d, "cache", "search") for d in [own] + siblings]


def cached_search(dirs, term):
    """Cached items of `repo:<REPO> <term>`, or None. Also reads the older two-query cache (`is:issue` + `is:pull-request`,
    both needed) and copies what it finds into the shared cache (dirs[0])."""
    q = f"repo:{REPO} {term}"
    for d in dirs:
        items = jload(search_cache_file(d, q))
        if items is not None:
            if d != dirs[0]:
                jdump(search_cache_file(dirs[0], q), items)
            return items
    for d in dirs:
        pair = [jload(search_cache_file(d, f"repo:{REPO} {kind} {term}")) for kind in ("is:issue", "is:pull-request")]
        if None not in pair:
            items = pair[0] + pair[1]
            jdump(search_cache_file(dirs[0], q), items)
            return items
    return None


TRACKER_PAGES = 50  # most pages of the tracker's list read by one `link`


def tracker_issues(args, tracker, refresh=False, fetch=None):
    """The issues of scan.json `tracker`, as the search cache holds them: a JSON list read page after page (from 0) until
    one is empty or repeats, `delay` seconds apart, once per UTC day (<flaky-scan>/.cache/search/<repo>/tracker-<day>.json).
    tracker: {"url", "page_param", "items": key of the list, "number", "title", "state", "created" (epoch): keys of an item,
    "closed": values of `state` that mean closed, "delay", "issue": address with {number}}."""
    import datetime as dt

    import gitlab_source
    path = os.path.join(search_cache_dirs(args)[0], f"tracker-{time.strftime('%Y-%m-%d', time.gmtime())}.json")
    found = None if refresh else jload(path)
    if found is not None:
        return found
    fetch = fetch or gitlab_source.Client(host_of(tracker["url"]), float(tracker.get("delay") or 1)).fetch
    found, closed = {}, {str(x) for x in tracker.get("closed") or []}
    for page in with_progress("list the tracker's issues, pages", range(TRACKER_PAGES)):
        try:
            rows = json.loads(fetch(f"{tracker['url']}&{tracker.get('page_param') or 'page'}={page}")).get(tracker["items"]) or []
        except RuntimeError as e:
            if not page or not str(e).endswith("HTTP 404"):
                raise
            rows = []  # past the last page
        new = {int(x[tracker["number"]]): x for x in rows if int(x[tracker["number"]]) not in found}
        if not new:
            break
        for n, x in new.items():
            found[n] = {"number": n, "title": x[tracker["title"]], "pr": False,
                        "state": "closed" if str(x.get(tracker["state"])) in closed else "open",
                        "created_at": dt.datetime.fromtimestamp(int(x.get(tracker["created"]) or 0), dt.timezone.utc).isoformat()}
    else:
        print(f"  ! tracker: {TRACKER_PAGES} pages read and more to come: the list is cut", file=sys.stderr)
    found = [found[n] for n in sorted(found)]
    jdump(path, found)
    return found


def tracker_matches(issues, terms):
    """The issues whose title names the test class (the method when the class is unknown) as a word; `terms`: search_terms."""
    rx = re.compile(r"(?<!\w)" + re.escape(terms[-1]) + r"(?!\w)") if terms else re.compile(r"(?!)")
    return [it for it in issues if rx.search(it["title"])]


def cmd_link(args):
    """Related issues/PRs of the flaky, state-leak and unknown entries (--classes): one search per term (the method
    name; also the class without --quick), issues and PRs together (`pr` comes from the item's pull_request field)."""
    # Skipped: entries with links or a `links_searched` date (unless --refresh), and entries that get no candidate
    # file (single_branch_noise; unless --all-entries).
    scan = jload(p(args, "scan.json"), {}) or {}
    if on_gitlab() and not scan.get("tracker"):
        print("link: scan.json has no `tracker`: nothing to search", file=sys.stderr)
        return
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    items, noise, _ = candidate_items(args, backlog, scan)
    scopes = {}
    for eid, e, scope, occ, meth in items:
        scopes.setdefault(eid, set()).add((eid, scope) in noise)
    todo, skipped = [], 0
    for k, e in sorted(backlog.items()):
        if ((e.get("classification_override") or e.get("classification")) not in args.classes
                or (not args.refresh and (e.get("links") or e.get("links_searched")))
                or (args.match and not re.search(args.match, k))):
            continue
        if not args.all_entries and scopes.get(k) == {True}:  # every candidate scope of the entry is noise
            skipped += 1
            continue
        todo.append(k)
    issues = tracker_issues(args, scan["tracker"], args.refresh) if on_gitlab() and todo and not args.dry_run else []
    dirs = search_cache_dirs(args)
    pacer = Pacer(args.sleep)
    today = time.strftime("%Y-%m-%d", time.gmtime())
    calls, hits, planned, fresh = 0, 0, set(), set()  # fresh: terms searched by this run (--refresh: once each)
    print(f"link: {len(todo)} entries to search, {skipped} skipped (no candidate file: candidate_min_branches; "
          f"--all-entries searches them)", file=sys.stderr)
    try:  # an interrupted link keeps the entries it finished (and the cache all its searches)
        for key in with_progress("link: entries", todo):
            links = {}
            terms = search_terms(backlog[key])[:1 if args.quick else 2]
            for term in terms[:1] if on_gitlab() else terms:
                if on_gitlab():  # one list for every entry
                    items_, term = tracker_matches(issues, search_terms(backlog[key])), "tracker"
                else:
                    items_ = None if args.refresh and term not in fresh else cached_search(dirs, term)
                if items_ is None:
                    if args.dry_run:
                        calls += term not in planned
                        planned.add(term)
                        continue
                    pacer.wait()
                    items_, headers = gh_search(f"repo:{REPO} {term}")
                    pacer.update(headers)
                    jdump(search_cache_file(dirs[0], f"repo:{REPO} {term}"), items_)
                    fresh.add(term)
                    calls += 1
                else:
                    hits += 1
                for it in items_:
                    if re.match(r"Release v\d", it["title"]):  # release PRs list every change: noise
                        continue
                    links[it["number"]] = {"number": it["number"], "title": it["title"][:120],
                                           "state": it["state"], "pr": it["pr"], "date": it["created_at"][:10],
                                           "matched": term}
            if args.dry_run or not terms:
                continue
            backlog[key]["links"] = [links[n] for n in sorted(links, reverse=True)][:6]
            backlog[key]["links_searched"] = today
            print(f"{key}: {len(links)} links", file=sys.stderr)
    finally:
        if not args.dry_run:
            jdump(outp(args, "backlog.json"), backlog)
            save_manual(args, backlog)
            write_stamp(args)
    print(f"link: {'would make' if args.dry_run else 'made'} {calls} search calls, {hits} answered from the cache"
          + (f", {pacer.slept:.0f} s paced" if pacer.slept else ""), file=sys.stderr)


# ---------------------------------------------------------------- report
def md(s):
    return (s or "").replace("|", "\\|").replace("\n", " ")


def cmd_report(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    order = {"flaky": 0, "state-leak": 0, "unknown": 1, "infra": 2, "real": 3}
    rows = sorted(backlog.values(), key=lambda e: (
        order.get(e.get("classification_override") or e["classification"], 9),
        -len(e["occurrences"]), e["id"]))
    meta = jload(p(args, "scan.json"), {}) or {}
    out = [f"# Flaky test backlog — {REPO}", "",
           f"Window: {meta.get('since', '?')} → {meta.get('until', '?')} · workflows: "
           f"{'every pipeline' if on_gitlab() else ', '.join(meta.get('workflows', WORKFLOWS))} · events: {', '.join(meta.get('events', ['push']))}",
           "", "Generated by `flaky_scan.py report` from `out/backlog.json` (do not edit this file; set manual fields with `annotate`).",
           "", "| # | test / signature | sig | class | why | occ | branches | jobs | first excerpt | runs | links | status |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, e in enumerate(rows, 1):
        occ = e["occurrences"]
        cls = e.get("classification_override") or e["classification"]
        runs = sorted({(o["run_id"], o.get("project") or "") for o in occ})
        fb = e.get("fixed_by") or {}
        fixed = f" (fixed by #{fb['pr']})" if fb.get("pr") else ""
        if (e.get("fix_check") or {}).get("open_branches"):
            fixed += f" — open on {', '.join(e['fix_check']['open_branches'])}"
        out.append("| {} | `{}` | {} | **{}** | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            i, md(e["key"]), e.get("sig", ""), cls, md(e["reason"]), len(occ),
            ", ".join(sorted({o["branch"] for o in occ})),
            md("; ".join(sorted({o["job"] for o in occ}))[:120]),
            md(occ[0]["excerpt"][:110] if occ else "(no occurrence left)"),
            " ".join(f"[{r}]({run_url(r, project)})" for r, project in runs[:4]) + (" …" if len(runs) > 4 else ""),
            " ".join(f"#{l['number']}{'(PR)' if l['pr'] else ''}" for l in e.get("links", [])[:4]) or "—",
            md(e.get("status", "new")) + md(fixed) + (f" — {md(e['notes'])}" if e.get("notes") else ""),
        ))
    with open(outp(args, "BACKLOG.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"wrote {outp(args, 'BACKLOG.md')} ({len(rows)} rows)", file=sys.stderr)


# ---------------------------------------------------------------- resolve (truncated logs)
GREP = re.compile(r"^\d+\) (?:Symfony\\|[\w\\]+::)|KO src[\\/]|Remaining (direct|self|indirect).*deprecation|Unsilenced deprecation|"
                  r"Legacy deprecation|Other deprecation|Fatal error|Timeout src[\\/]|^(FAILURES|ERRORS)!|^\s*\d+x(: | in )")


def host_of(url):
    from urllib.parse import urlsplit
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:  # not a valid URL (a test's `http://[::1`, a message cut inside the brackets)
        return "?"


def scrub(text):
    """Replace any URL by its host so signed query strings are never printed or stored."""
    return re.sub(r"https?://[^\s\"']+", lambda m: host_of(m.group(0)), text)


def grep_lines(text, limit=40):
    return grep_stream(text.splitlines(), limit)


def grep_stream(raw_lines, limit=40):
    """grep_lines over an iterable of raw lines, one pass with one line of lookahead; stops once `limit` lines are found
    (later ones would be cut anyway)."""
    out, follow = [], False

    def add(b):
        b = scrub(b)[:220]
        if b and b not in out:
            out.append(b)
    for raw in raw_lines:
        l = clean(raw)
        if follow:  # the line after a `<n>x` count line
            add(l.strip())
            follow = False
        if len(out) >= limit:
            break
        if GREP.search(l):
            add(l)
            follow = bool(re.match(r"^\s*\d+x", l))
    return out[:limit]


def fetch_url(url, dest):
    r = subprocess.run(["curl", "-sS", "-L", "--max-time", "180", "-o", dest, "-w", "%{http_code}", url],
                       capture_output=True, text=True)
    return (r.stdout.strip() or "000"), scrub(r.stderr.strip())[:300]


# extract: what triage, fixer and reviewer read of a failed job (failure output and its surroundings, never the whole log)
EXTRACT_DIR = "extracts"  # <state dir>/extracts/<job>.txt, committable: the logs themselves stay in the git-ignored cache/
EXTRACT_LISTED = re.compile(r"^\s+[⨯!]\s")  # Collision listing: a failed or warned test
EXTRACT_BLOCK = re.compile(r"^\s+FAILED\s|^\d+\) [\w\\]+::")  # Collision failure block, PHPUnit numbered failure
EXTRACT_BLOCK_END = re.compile(r"^\s+FAILED\s|^\d+\) [\w\\]+::|^\s*Tests:\s")
EXTRACT_SUMMARY = re.compile(r"^\s*(?:Tests:|Duration:|Time:|ERRORS!|FAILURES!|OK \(|There (?:was|were) \d+ )")
EXTRACT_ERROR = re.compile(r"##\[error\]|Fatal error|Segmentation fault|Premature end of PHP process|KO src[\\/]")
EXTRACT_VERSION = 1  # the header names it: a rule change raises it, and `extract` rewrites the files of an older one


def extract_text(raw_lines, head, before=25, block=60):
    """The extract of one job log: its failing and warned tests with 3 lines before, 1 after and their class header
    (Collision listing), each
    failure block up to `block` lines or the next block (Collision `FAILED`, PHPUnit `N) Class::method`), the summary
    lines, the `before` lines ahead of each `##[error]` / fatal / segfault line and 2 after, the step headers. Kept lines
    are `<line number>: <line>` with their timestamps, colours stripped, URLs cut to their host; `...` marks a gap."""
    raw = [scrub(ANSI.sub("", l)) for l in raw_lines]
    body = [TS.sub("", l) for l in raw]
    keep, header = set(), None

    def add(a, b):
        keep.update(range(max(0, a), min(len(raw), b)))
    for i, l in enumerate(body):
        if COLLISION_CLASS.match(l):
            header = i
        if EXTRACT_LISTED.match(l):
            add(i - 3, i + 2)
            if header is not None:
                add(header, header + 1)
        elif EXTRACT_BLOCK.match(l):
            j = i + 1
            while j < len(body) and j < i + block and not EXTRACT_BLOCK_END.match(body[j]):
                j += 1
            add(i, j)
        elif EXTRACT_SUMMARY.match(l) or l.startswith("##[group]Run "):
            add(i, i + 1)
        if EXTRACT_ERROR.search(l):
            add(i - before, i + 3)
    out, prev = [f"{head} ({len(raw)} lines; extract v{EXTRACT_VERSION})"], -1
    for i in sorted(keep):
        if i != prev + 1:
            out.append("...")
        out.append(f"{i + 1}: {raw[i][:600]}")
        prev = i
    return "\n".join(out) + "\n"


def cmd_extract(args):
    """cache/logs -> <dir>/extracts/<job>.txt (extract_text). A file of the current EXTRACT_VERSION newer than its
    cached log is kept unless --refresh; an older one is rebuilt and rewritten only when its bytes change. The content
    depends on the log alone, so a rebuild gives the same bytes."""
    n = kept = 0
    for meta_path in with_progress("extract: job logs", sorted(glob.glob(p(args, "cache", "jobs", "*.json")))):
        job = jload(meta_path)
        dest = p(args, EXTRACT_DIR, f"{job['id']}.txt")
        if not log_file(args, job["id"]):
            continue
        old = None
        if os.path.exists(dest) and not args.refresh:
            with open(dest, encoding="utf-8") as f:
                old = f.read()
            # the log is read again only when it changed after the extract; the bytes still come from the log alone.
            # Same time = read again: file times move by steps of some ms, so the log may have been replaced since
            if (old.split("\n", 1)[0].endswith(f"extract v{EXTRACT_VERSION})")
                    and os.stat(log_file(args, job["id"])).st_mtime_ns < os.stat(dest).st_mtime_ns):
                kept += 1
                continue
        text = extract_text(raw_log_lines(args, job["id"]),
                            f"# job {job['id']} run {job.get('run_id')} {job.get('name', '')}".rstrip())
        if text == old:
            os.utime(dest)
            kept += 1
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
        n += 1
    print(f"extract: {n} files written to {p(args, EXTRACT_DIR)}, {kept} already there (--refresh rewrites them)",
          file=sys.stderr)


def run_months(args):
    """run id -> YYYY-MM of its creation: allruns.jsonl, else runs.jsonl's date, else cache/runs/<run>.json."""
    months = {rid: (r.get("created_at") or "")[:7] for rid, r in load_allruns(args).items()}
    for rid, r in load_ledger(args).items():
        months.setdefault(rid, (r.get("date") or "")[:7])
    return months


def archive_dest(month, dest_dir):
    """The archive directory, symlinks resolved, or exit: `month` is YYYY-MM and no git work tree holds the directory
    (any repository, not only the state dir's: one `git add` would publish the logs)."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month or ""):
        sys.exit(f"archive: month {month!r} is not YYYY-MM")
    dest_dir = os.path.realpath(dest_dir)
    probe = dest_dir
    while not os.path.isdir(probe):
        probe = os.path.dirname(probe)
    top = subprocess.run(["git", "-C", probe, "rev-parse", "--show-toplevel"], capture_output=True,
                         text=True).stdout.strip()
    if top:
        sys.exit(f"archive: {dest_dir} is inside the git work tree {top}: give a directory outside any")
    return dest_dir


def archive_path(args, month, dest_dir):
    return os.path.join(os.path.realpath(dest_dir), f"{os.path.basename(os.path.normpath(args.dir))}-logs-{month}.tar.xz")


def archived_members(path):
    """{member name: bytes} of an existing month archive ({} when there is none), or exit when it is damaged: it is
    never replaced then, since it may hold logs that can no longer be fetched."""
    import lzma
    import tarfile
    if not os.path.exists(path):
        return {}
    try:
        with tarfile.open(path) as old:
            return {m.name: old.extractfile(m).read() for m in old.getmembers() if m.isfile()}
    except (tarfile.TarError, EOFError, lzma.LZMAError, OSError) as e:
        sys.exit(f"archive: {path} is damaged ({e}): repair or move it by hand; it is not replaced")


def archive_logs(args, month, dest_dir):
    """The cached logs (decompressed) and job metas of the jobs whose run was created in `month` -> one
    <dest_dir>/<state dir>-logs-<month>.tar.xz, outside any git work tree. An existing archive of that month is
    merged, never shrunk: a member no longer cached is kept, a cached one replaces its archived copy. Members sorted,
    times and owners zeroed: the same members give the same bytes."""
    import io
    import lzma
    import tarfile
    dest_dir = archive_dest(month, dest_dir)
    months, cached = run_months(args), {}
    for meta_path in with_progress("archive: job logs", sorted(glob.glob(p(args, "cache", "jobs", "*.json")))):
        job = jload(meta_path)
        rid = job.get("run_id")
        if not log_file(args, job["id"]) or months.get(rid, (jload(p(args, "cache", "runs", f"{rid}.json"), {}) or {})
                                                        .get("created_at", "")[:7]) != month:
            continue
        cached[f"jobs/{job['id']}.json"] = open(meta_path, "rb").read()
        cached[f"logs/{job['id']}.log"] = read_log(args, job["id"]).encode("utf-8")
    path = archive_path(args, month, dest_dir)
    if not cached:
        print(f"archive: no cached log of a run created in {month}"
              + (f"; {path} left as it is" if os.path.exists(path) else ""), file=sys.stderr)
        return None
    members = archived_members(path)
    kept = sum(1 for n in members if n.startswith("logs/") and n not in cached)
    members.update(cached)
    order = lambda n: (int(re.sub(r"\D", "", n) or 0), n.startswith("logs/"), n)  # per job: meta, then log
    os.makedirs(dest_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest_dir, suffix=".tmp")
    try:
        with open(fd, "wb") as raw, lzma.open(raw, "wb", preset=6) as xz, tarfile.open(fileobj=xz, mode="w") as tar:
            for name, data in with_progress("archive: files compressed", sorted(members.items(), key=lambda kv: order(kv[0]))):
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(data), 0, 0o644
                tar.addfile(info, io.BytesIO(data))
    except BaseException:
        os.unlink(tmp)
        raise
    os.replace(tmp, path)
    print(f"archive: {sum(1 for n in members if n.startswith('logs/'))} job logs of {month} ({kept} kept from the "
          f"existing archive, no longer cached) -> {path} ({os.path.getsize(path)} bytes)", file=sys.stderr)
    return path


def ordered_map(fn, items, workers):
    """fn(item) for every item, `workers` calls at a time and at most 2 * workers items ahead (bounded memory); yields the
    results in item order, so the caller writes them as a sequential run would. workers <= 1: plain map."""
    items = list(items)
    if workers <= 1:
        yield from map(fn, items)
        return
    from concurrent.futures import ThreadPoolExecutor
    pool, window = ThreadPoolExecutor(max_workers=workers), []
    try:
        for i in range(len(items)):
            while len(window) < min(len(items), i + 1 + 2 * workers):
                window.append(pool.submit(fn, items[len(window)]))
            yield window[i].result()
            window[i] = None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def cmd_resolve(args):
    """UNATTRIBUTED jobs: stored tail -> check-run annotations -> full log -> none (--full-logs: full log always).
    args.keep_rows (`scan`): a job that resolve.json already settles keeps its row, with no call: its log was read, or is
    gone (404, 410). So a checkout without cache/ asks for the new jobs only, and a row outlives its log."""
    if on_gitlab():  # a job log needs a token there: never read in number
        print("resolve: nothing to do on GitLab: a job's failures come from its JUnit report. Read the log of one job by "
              "hand (KNOWLEDGE.md \"This analysis\" says with which token).", file=sys.stderr)
        return
    recs = load_failures(args)
    meta_by_job = {r["job_id"]: r for r in recs}
    jobs = sorted({r["job_id"] for r in recs if r["kind"] == "unattributed"} | set(args.jobs or []))
    urls = jload(args.log_urls, {}) if args.log_urls else {}
    todo = [jid for jid in jobs if not out_of_scope(args.skip_branches, meta_by_job.get(jid, {}).get("branch", "?"),
                                                     meta_by_job.get(jid, {}).get("base"))]

    kept = {r["job_id"]: r for r in jload(p(args, "resolve.json"), None) or []
            if r.get("fetch") in ("gh api ok", "HTTP 200") or re.search(r"HTTP 4(04|10)\b", r.get("fetch") or "")
            } if getattr(args, "keep_rows", False) else {}
    asked = [jid for jid in todo if jid not in kept]
    jdump(p(args, "cache", "resolve-asked.json"), asked)  # what this run fetched, for scan-report

    def attempt(jid):
        """Network part of one job (annotations, full log), run in a worker: returns (row, downloaded full log text or
        None, grep of the stored log, reused). A full log already in cache/ (full_log_marked) is reused, and so are the
        annotations in cache/annotations/, unless --refetch: no gh call, and the row a call would give. Writes nothing
        but its own cache/annotations/<job>.json and temporary cache/full/<job>.log."""
        m = meta_by_job.get(jid, {})
        row = {"job_id": jid, "run_id": m.get("run_id"), "branch": m.get("branch", "?"),
               "workflow": m.get("workflow", "?"), "job": m.get("job", "?"),
               "source": "none", "lines": [], "log_host": None, "fetch": None}
        text, reused = None, False
        nonempty = [False]

        def stream():
            for l in raw_log_lines(args, jid):
                nonempty[0] = True
                yield l
        tail = grep_stream(stream())  # the stored log, read once; a full one is also what `cached` stands for
        url = urls.get(str(jid))
        cached = not args.refetch and not (not url and args.no_gh) and nonempty[0] and full_log_marked(args, jid)
        if any(re.match(r"^\d+\) (?:Symfony\\|[\w\\]+::)|.*KO src|.*Fatal error", l) for l in tail):
            row.update(source="tail", lines=tail)
        if row["source"] == "none" and not args.no_gh and not (cached and args.full_logs):  # the full log decides
            try:
                ann_path = p(args, "cache", "annotations", f"{jid}.json")
                ann = None if args.refetch else jload(ann_path)
                if ann is None:  # a finished check-run's annotations no longer change; an error is not cached
                    ann = json.loads(gh(f"repos/{REPO}/check-runs/{jid}/annotations") or "[]")
                    jdump(ann_path, ann)
                msgs = [scrub(f"{a.get('annotation_level')}: {a.get('message', '')}".replace("\n", " "))[:220] for a in ann]
                msgs = [x for x in msgs if not re.search(r"Process completed with exit code|Node\.js \d+", x)]
                if msgs:
                    row.update(source="annotations", lines=msgs)
            except RuntimeError as e:
                row["annotations_error"] = scrub(str(e))[:200]
        if row["source"] == "none" or (args.full_logs and row["source"] in ("tail", "annotations")):
            dest = p(args, "cache", "full", f"{jid}.log")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            ok = False
            if cached:  # already stored by collect or an earlier resolve: the row a download would give
                reused = True
                row.update(source="full log", lines=tail, log_host=host_of(url) if url else None,
                           fetch="HTTP 200" if url else "gh api ok")
            elif url:
                row["log_host"] = host_of(url)
                code, err = fetch_url(url, dest)
                row["fetch"] = f"HTTP {code}" + (f" - {err}" if err else "")
                ok = code == "200"
            elif not args.no_gh:
                try:
                    with open(dest, "w", encoding="utf-8") as f:
                        f.write(gh(f"repos/{REPO}/actions/jobs/{jid}/logs"))
                    row["fetch"], ok = "gh api ok", True
                except RuntimeError as e:
                    row["fetch"] = scrub(str(e))[:300]
            else:
                row["fetch"] = "no URL and --no-gh"
            if ok and os.path.getsize(dest) > 0:
                with open(dest, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                row.update(source="full log", lines=grep_lines(text))
            if os.path.exists(dest):
                os.remove(dest)  # a full log is kept gzipped in cache/logs (save_job, below)
        return row, text, tail, reused

    rows, nreused, stored = [kept[jid] for jid in todo if jid in kept], 0, 0
    for row, text, tail, reused in with_progress_of(
            "resolve: jobs", len(asked), ordered_map(attempt, asked, args.parallel)):  # written in job order, as sequential
        nreused += reused
        if text is not None and not reused:  # longest log wins; `all` re-attributes
            stored += 1
            save_job(args, row["run_id"] or 0, row["job_id"], meta_by_job.get(row["job_id"], {}).get("job", ""), text,
                     full=True)
        if row["source"] == "none":
            row["lines"] = tail[:3] or ["unattributed (log truncated)"]
        rows.append(row)
    rows.sort(key=lambda r: r["job_id"])
    jdump(p(args, "resolve.json"), rows)
    out = ["# Unattributed jobs - resolution attempts", "",
           "Order: stored tail -> check-run annotations -> full log (signed URL / gh) -> none. Signed query strings are never stored.", "",
           "| job | branch | job name | run | source | log host | fetch | extracted lines |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append("| {} | {} | {} | [{}]({}) | **{}** | {} | {} | {} |".format(
            r["job_id"], r["branch"], md(r["job"]), r["run_id"], run_url(r["run_id"]), r["source"],
            r["log_host"] or "-", md(r["fetch"] or "-"), md("<br>".join(r["lines"][:10]))))
    with open(p(args, "RESOLVE.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    by = {}
    for r in rows:
        by[r["source"]] = by.get(r["source"], 0) + 1
    print(f"resolve: {len(rows)} jobs {dict(sorted(by.items()))}, {len(rows) - len(asked)} settled before, {nreused} full logs reused from the cache "
          f"(--refetch downloads them); wrote RESOLVE.md (run `all` next)", file=sys.stderr)
    return stored  # logs the next parse has to read


ACCEPT_ALONE = ("status", "override", "notes", "append_notes", "board", "fixed_by", "merged_at", "fix_commit", "all_sigs",
                "cause", "cleared")


def accept_suggested(args, backlog):
    """`annotate --accept-suggested T|D --owner <who> [--match <regex>]`: every open entry that carries that suggested
    verdict (and whose id the regex matches) takes status not-flaky, override real on a flaky, state-leak or unknown
    class, the owner, and a dated note naming the rule, the confirmer and the evidence. Returns the entries touched."""
    import datetime as dt
    rule, who = args.accept_suggested, args.owner
    if not who:
        sys.exit("--accept-suggested needs --owner <who>: the note names who confirmed the rule")
    extra = [f for f in ACCEPT_ALONE if getattr(args, f, None) not in (None, False, [])]
    if extra:
        sys.exit(f"--accept-suggested takes --owner and --match only, got {', '.join('--' + f.replace('_', '-') for f in extra)}")
    rx = getattr(args, "match_flag", None) or args.match
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    hits = []
    for eid in sorted(backlog):
        e = backlog[eid]
        s = next((x for x in e.get("suggested") or [] if x["rule"] == rule), None)
        if not s or e.get("status", "new") not in OPEN_STATUSES or (rx and not re.search(rx, eid)):
            continue
        e["status"], e["owner"] = "not-flaky", who
        if (e.get("classification_override") or e["classification"]) in TEST_CLASSES + ("unknown",):
            e["classification_override"] = "real"
        line = f"{day}: rule {rule} suggested, confirmed by {who}: {s['evidence']}"
        e["notes"] = f"{e['notes']}\n{line}" if e.get("notes") else line
        e.pop("inherited_from", None)
        e.pop("suggested")
        e.pop("suggest_check", None)
        hits.append(eid)
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)
    print(f"accept-suggested {rule}: {len(hits)} entries set not-flaky (override real)", file=sys.stderr)
    return hits


def cleared_option(args, e):
    """{branch: {"until", "why"} or None to remove it} of `annotate --cleared BRANCH=DAY --why`, {} without it."""
    spec, why = getattr(args, "cleared", None), (getattr(args, "why", None) or "").strip()
    if spec is None:
        if why:
            sys.exit("--why goes with --cleared")
        return {}
    b, _, day = spec.partition("=")
    if not b or day and not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
        sys.exit(f"--cleared {spec!r}: BRANCH=YYYY-MM-DD, the day of the last failure looked at ('BRANCH=' removes it)")
    if args.fixed_by == "" or not (args.fix_commit or (e.get("fixed_by") or {}).get("commits")):
        sys.exit("--cleared: the entry has no fix commit, so nothing says that a failure came after its fix")
    if bool(day) != bool(why):
        sys.exit("--cleared: a day needs --why, what failed there instead of this; a removal takes none")
    return {b: {"until": day, "why": why} if day else None}


# `lowest` alone is the dependencies' (`PHP 8.2, lowest`), but for a lowest PHP or browser (`lowest-php`, `chrome-lowest`)
DEPS_JOB = re.compile(r"\b(?:low|high)(?:est)?[ _-]?dep|(?<!chrome-)(?<!firefox-)\blowest\b(?![ -]php)", re.I)
EPOCHS = re.compile(r"(?<![\d.])(1\d{9})(?!\d|\.\d).*?(?<![\d.])(1\d{9})(?!\d|\.\d)")  # two timestamps in seconds, in one message
ON_FILE_NOTE, ON_FILE_NOTES = 500, 6  # characters of a note shown, its end (the latest lines); notes shown at most


def same_repo_dirs(args):
    """This state directory, then those beside it that scan the same repository."""
    here = os.path.abspath(args.dir)
    repo = lambda d: ((jload(os.path.join(d, "scan.json"), {}) or {}).get("repo") or DEFAULT_REPO).lower()
    return [here] + [d for d in sorted(glob.glob(os.path.join(os.path.dirname(here), "*")))
                     if d != here and os.path.exists(os.path.join(d, "scan.json")) and repo(d) == repo(here)]


def on_file(args, entries, slug):
    """What to compare with the mechanism of cause `slug` before `entries` (backlog entries) join it, as lines: failures in jobs
    of other dependency versions only; timestamps that are off by whole minutes; the entries of the same test class and signature
    under another cause or board record (the cause's when the entry has none); the notes on their tests, one text once,
    ON_FILE_NOTES at most. In every state directory of the repository. It says what is there, never which is right."""
    tests, sigs = {method_of(e["key"]) for e in entries}, {(class_of(e["key"]), e["sig"]) for e in entries}
    out, notes, board = [], {}, (load_causes(args).get(slug) or {}).get("board")
    occ = [o for e in entries for o in e["occurrences"]]
    if occ and all(DEPS_JOB.search(o.get("job") or "") for o in occ):
        out.append(f"every failure is in a job with other dependency versions ({', '.join(sorted({o['job'] for o in occ})[:3])}): compare the "
                   "versions it installed with those of a green job, and read the workflow and its script")
    off = [abs(int(m[1]) - int(m[2])) for o in occ for m in [EPOCHS.search(o.get("excerpt") or "")] if m]
    whole = collections.Counter(x for x in off if x and x % 60 == 0)
    if whole:
        rest = len(off) - sum(whole.values())
        out.append(f"timestamps off by exactly {', '.join(f'{s} s ({n} failures)' for s, n in sorted(whole.items()))}, of {len(off)} "
                   "compared: a slow runner gives no round number (time zone, clock change, rounding?)"
                   + (f"; the others ({rest}) may be another cause" if rest else ""))
    for d in same_repo_dirs(args):
        name, others = os.path.basename(d), {}
        causes = load_causes(argparse.Namespace(dir=d))
        for eid, m in sorted((jload(os.path.join(d, "manual.json"), {}) or {}).items()):
            key, _, sig = eid.rpartition("#")
            note = " | ".join((m.get("notes") or "").split("\n"))
            if note and method_of(key) in tests:
                notes.setdefault(note, []).append(f"{name}, {eid}")
            cause = m.get("cause") or ""
            rec = m.get("board") or (causes.get(cause) or {}).get("board") or ""
            if (cause or rec) and (class_of(key), sig) in sigs and cause != slug and not (board and rec == board):
                others.setdefault((cause, rec), []).append(key)
        for (cause, rec), keys in sorted(others.items()):
            out.append(f"same class and message, {name}: {', '.join(x for x in (cause and f'cause {cause}', rec and f'record {rec}') if x)}, "
                       f"{len(keys)} entr{'y' if len(keys) == 1 else 'ies'}, e.g. {keys[0]}")
    own = {f"{os.path.basename(os.path.abspath(args.dir))}, {e['key']}#{e['sig']}" for e in entries}
    for note, ids in sorted(notes.items(), key=lambda x: own.isdisjoint(x[1]))[:ON_FILE_NOTES]:  # the entries' own notes first
        out.append(f"note, {ids[0]}{f' and {len(ids) - 1} more' if len(ids) > 1 else ''}: {'… ' if len(note) > ON_FILE_NOTE else ''}{note[-ON_FILE_NOTE:]}")
    if len(notes) > ON_FILE_NOTES:
        out.append(f"{len(notes) - ON_FILE_NOTES} more notes on these tests, in manual.json")
    return out


def print_on_file(slug, lines):
    if lines:
        print(f"on file, to compare with the mechanism of {slug}:", *(f"  - {x}" for x in lines), sep="\n", file=sys.stderr)


def cmd_annotate(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    if getattr(args, "accept_suggested", None):
        return accept_suggested(args, backlog)
    if getattr(args, "match_flag", None):
        args.match = args.match_flag
    if args.match is None:
        sys.exit("annotate: give the regex selecting the entry")
    hits = [k for k in sorted(backlog) if re.search(args.match, k)]
    if len(hits) > 1 and args.all_sigs:
        # read once, for all of them, and before the first is saved: a new note replaces the one to compare with
        lines = on_file(args, [backlog[h] for h in hits], args.cause) if getattr(args, "cause", None) else []
        for h in hits:
            sub_args = argparse.Namespace(**{**vars(args), "match": "^" + re.escape(h) + "$", "match_flag": None,
                                             "all_sigs": False, "quiet_on_file": True})
            cmd_annotate(sub_args)
        print_on_file(args.cause, lines)
        return
    if len(hits) != 1:
        sys.exit(f"--match must select exactly one entry, got {len(hits)}: {hits[:5]}")
    if args.fixed_by == "" and (args.merged_at or args.fix_commit):
        sys.exit("--fixed-by '' removes the whole fix record: not with --merged-at or --fix-commit")
    e = backlog[hits[0]]
    clear = cleared_option(args, e)
    was = {f: json.dumps(e.get(f), sort_keys=True) for f in INHERIT_FIELDS}
    if args.status:
        e["status"] = args.status
        e["ruled_on"] = time.strftime("%Y-%m-%d", time.gmtime()) if args.status == "wontfix" else ""
    if args.owner is not None:
        e["owner"] = args.owner
    if args.override is not None:
        e["classification_override"] = args.override
    elif args.status == "not-flaky" and (e.get("classification_override") or e["classification"]) in TEST_CLASSES + ("unknown",):
        e["classification_override"] = "real"  # the triage's verdict, so status and class agree; --override wins
    if args.notes is not None:
        e["notes"] = args.notes
    if args.append_notes:
        import datetime as dt
        line = f"{dt.datetime.now(dt.timezone.utc).date().isoformat()}: {args.append_notes}"
        e["notes"] = f"{e['notes']}\n{line}" if e.get("notes") else line
    if args.board is not None:
        e["board"] = args.board
    if getattr(args, "cause", None):
        # Checked after --status and --override, so one call can set the verdict and the cause.
        causes = load_causes(args)
        cls = e.get("classification_override") or e["classification"]
        if args.cause not in causes:
            sys.exit(f"--cause {args.cause}: no such slug in {p(args, 'causes.json')} (create it with `cause`)")
        if causes[args.cause].get("lead"):
            sys.exit(f"--cause {args.cause}: the cause of a red branch, which has no entry: its card shows the branch's own")
        status = e.get("status", "new")
        if is_ci(e) and status != "triaged":
            sys.exit(f"--cause: {hits[0]} is a CI entry (class infra or kind fatal) with status {status}; a CI card takes "
                     "status triaged, e.g. --status triaged")
        if not is_ci(e) and (cls not in TEST_CLASSES or status in ("new", "not-flaky")):
            sys.exit(f"--cause: {hits[0]} has no flaky or state-leak verdict (class {cls}, status {status}); "
                     "set it first, e.g. --status triaged --override flaky")
        cb = causes[args.cause].get("board") or ""
        if e.get("board") and cb and e["board"] != cb:
            sys.exit(f"--cause {args.cause}: the entry's board {e['board']} differs from the cause's board {cb}")
        e["cause"] = args.cause
    elif getattr(args, "cause", None) == "":
        e["cause"] = ""
    if args.status or args.override is not None or args.board is not None or getattr(args, "cause", None) is not None:
        # A verdict leaves the entry with a next action: a triaged flaky entry sits on a card (cause or board record).
        causes = load_causes(args)
        cls, status = e.get("classification_override") or e["classification"], e.get("status", "new")
        mine = card_type(e)
        if e.get("cause") in causes and mine:  # checked here so that --override alone cannot mix a cause either
            mixed = sorted(k for k, o in backlog.items()
                           if k != hits[0] and o.get("cause") == e["cause"] and card_type(o) not in (None, mine))
            if mixed:
                sys.exit(f"{hits[0]}: cause {e['cause']} holds {card_type(backlog[mixed[0]])} entries ({mixed[0]}), "
                         f"this entry is {mine}; a cause holds CI entries only, flaky entries only or state-leak "
                         "entries only")
            if mine != "ci" and causes[e["cause"]].get("actionable"):
                sys.exit(f"{hits[0]}: cause {e['cause']} has an actionable verdict, which only a CI card takes")
        if status == "triaged" and is_ci(e) and e.get("cause") not in causes:
            sys.exit(f"{hits[0]}: a triaged CI entry names its CI card: add --cause <slug> (create it with `cause`)")
        if status == "triaged" and cls == "real" and not is_ci(e):
            sys.exit(f"{hits[0]}: status triaged with class real; a real failure is --status not-flaky")
        if (status == "triaged" and cls in TEST_CLASSES and not is_ci(e) and e.get("cause") not in causes
                and not effective_board(e, causes)):
            sys.exit(f"{hits[0]}: a {cls} verdict names its cause: add --cause <slug> (create it with `cause`), "
                     "or claim a board record with --board")
    if args.fixed_by == "":
        e["fixed_by"] = {}
        e.pop("fix_check", None)  # its regressed runs were those of that fix
    elif args.fixed_by is not None or args.fix_commit:
        fb = dict(e.get("fixed_by") or {})
        if args.fixed_by is not None:
            fb["pr"] = int(args.fixed_by)
        if args.merged_at:
            fb["merged_at"] = args.merged_at
        commits = dict(fb.get("commits") or {})
        for spec in args.fix_commit or []:
            b, _, sha = spec.partition("=")
            commits[b] = sha[:11]
        fb["commits"] = commits
        e["fixed_by"] = fb
    if clear:
        fb = {k: v for k, v in e["fixed_by"].items() if k != "cleared"}
        left = {b: x for b, x in {**(e["fixed_by"].get("cleared") or {}), **clear}.items() if x}
        e["fixed_by"] = {**fb, "cleared": left} if left else fb
        e["fix_check"] = fix_check(e, None, e.get("fix_check") or {})
    if e.get("inherited_from") and any(json.dumps(e.get(f), sort_keys=True) != v for f, v in was.items()):
        e.pop("inherited_from")  # an own decision: every inherited field is now this directory's
    if getattr(args, "cause", None) and not getattr(args, "quiet_on_file", False):  # --all-sigs prints for all of them
        print_on_file(args.cause, on_file(args, [e], args.cause))
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)
    print(f"{hits[0]}: status={e['status']} override={e['classification_override'] or '-'}"
          f"{' cause=' + e['cause'] if e.get('cause') else ''}"
          f"{' fixed_by=#' + str(e['fixed_by']['pr']) if (e.get('fixed_by') or {}).get('pr') else ''}", file=sys.stderr)


def cmd_cause(args):
    """Create or edit one cause of causes.json. A new slug needs --title and --mechanism; a board record is held by
    one cause at most (one card per record on the board)."""
    if not CAUSE_SLUG.match(args.slug) or BOARD_ID.match(args.slug):
        sys.exit(f"cause {args.slug!r}: a slug is lowercase letters, digits and hyphens, 40 characters at most, "
                 "and not shaped like a board id (a card id is the slug, or the board id for a record with no cause)")
    causes = jload(p(args, "causes.json"), {}) or {}
    c = dict(causes.get(args.slug) or {})
    new = args.slug not in causes
    for f in ("title", "mechanism", "fix_idea", "ticket"):
        if getattr(args, f, None) is not None:
            c[f] = getattr(args, f).strip()
    if getattr(args, "confidence", None) is not None:
        c["confidence"] = args.confidence
    elif c.get("mechanism") != (causes.get(args.slug) or {}).get("mechanism"):
        c["confidence"] = ""  # it was said of the other mechanism
    lead = getattr(args, "lead", None)
    if lead:
        a = next((a for a in alert_states(args) if lead_named(a, lead)), None)
        if not a:
            sys.exit(f"cause --lead {lead!r}: no branch of {args.dir} that stays red has this id (`alerts --all` lists them)")
        other = sorted(s for s, o in lead_causes(args).items() if s != args.slug and lead_named(a, o["lead"]))
        if other:
            sys.exit(f"cause --lead {lead}: already the lead of cause {other[0]}")
        mine = sorted(k for k, o in (jload(outp(args, "backlog.json"), {}) or {}).items() if o.get("cause") == args.slug)
        if mine:
            sys.exit(f"cause {args.slug}: it has entries ({mine[0]}); the cause of a red branch has none")
        lead = a["sig"]
    if lead is not None:
        c["lead"] = lead
    if args.evidence is not None:
        c["evidence"] = [x.strip() for x in args.evidence if x.strip()]
    if args.board is not None:
        if args.board and not BOARD_ID.match(args.board):
            sys.exit(f"cause --board {args.board!r}: a board record id looks like fix-12, ux-03 or fix-02-sqlcommon")
        held = sorted(s for s, o in causes.items() if s != args.slug and o.get("board") == args.board)
        if args.board and held:
            sys.exit(f"cause --board {args.board}: already held by cause {held[0]}")
        c["board"] = args.board
    actionable = getattr(args, "actionable", None)
    if (getattr(args, "by", None) is not None or getattr(args, "why", None) is not None) and actionable not in ("yes", "no"):
        sys.exit(f"cause {args.slug}: --by and --why go with --actionable yes|no")
    if actionable and c.get("lead"):
        sys.exit(f"cause {args.slug}: --actionable is for CI cards, not for the cause of a red branch")
    if actionable:
        if not ((args.by or "").strip() and (args.why or "").strip()):
            sys.exit(f"cause {args.slug}: --actionable {actionable} needs --by <who> and --why '<text>'")
        backlog = jload(outp(args, "backlog.json"), {}) or {}
        tests = sorted(k for k, o in backlog.items() if o.get("cause") == args.slug and not is_ci(o))
        if tests:
            sys.exit(f"cause {args.slug}: --actionable is for CI cards, and {tests[0]} is a test entry; a flaky entry "
                     "the team will not fix takes status wontfix")
        import datetime as dt
        c.update(actionable=actionable, actionable_by=args.by.strip(), actionable_why=args.why.strip(),
                 actionable_on=dt.datetime.now(dt.timezone.utc).date().isoformat())
    elif actionable == "":
        c.update({f: "" for f in ACTIONABLE_FIELDS})
    if new and not (c.get("title") and c.get("mechanism")):
        sys.exit(f"cause {args.slug}: a new cause needs --title and --mechanism")
    causes[args.slug] = {f: c.get(f, [] if f == "evidence" else "") for f in CAUSE_FIELDS}
    jdump(p(args, "causes.json"), causes)
    if args.mechanism is not None:
        if not c.get("confidence"):
            print(f"cause {args.slug}: say how the mechanism is known: --confidence {'|'.join(CONFIDENCE)}", file=sys.stderr)
        if not new:
            ensure_out(args)
        members = [e for _, e in sorted((jload(outp(args, "backlog.json"), {}) or {}).items()) if e.get("cause") == args.slug]
        if members:
            print_on_file(args.slug, on_file(args, members, args.slug))
    print(f"cause {args.slug}: {'created' if new else 'updated'}"
          f"{' (board ' + causes[args.slug]['board'] + ')' if causes[args.slug]['board'] else ''}"
          f"{' (ticket ' + causes[args.slug]['ticket'] + ')' if causes[args.slug]['ticket'] else ''}"
          f"{' (actionable ' + causes[args.slug]['actionable'] + ')' if causes[args.slug]['actionable'] else ''}", file=sys.stderr)


# ---------------------------------------------------------------- claim / close
CLAIM_TAKEN = 3  # exit code of `claim`: another board record holds the cause or entry (0 claimed, 1 error, 2 usage)
PUSH_ATTEMPTS = 5


def cmd_claim(args):
    """Record a board record on a cause or entry, on origin's main, and print one line."""
    code, line = claim(args)
    print(line)
    if code:
        sys.exit(code)


def claim(args):
    """(exit code, line) of cmd_claim."""
    if not BOARD_ID.fullmatch(args.board):
        sys.exit(f"claim --board {args.board!r}: a board record id looks like fix-12, ux-03 or fix-02-sqlcommon")

    def build(top, base, prefix, tmp):
        held, what, name, state = claim_record(args, top, base, prefix, tmp)
        if held and held != args.board:
            return CLAIM_TAKEN, f"already taken: {what} is {held}", {}, ""
        if held:
            return 0, f"claimed: {what} is {held} (already on main)", {}, ""
        return (0, f"claimed: {what} is {args.board}", {f"{prefix}/{name}": os.path.join(state, name)},
                f"[A] {os.path.basename(prefix)}: {args.board} claims {what}")
    return commit_on_main(args.dir, "claim", "claimed", build)


def commit_on_main(cwd, cmd, done, build):
    """(exit code, line). Commit files on origin's main and push them. `build(top, base, prefix, tmp)`, with `prefix` the path
    of `cwd` in the repository, reads commit `base` and returns (exit code, line, {path in the repository: file to
    commit there}, message); a code other than 0, or no file: nothing to commit. The commit is built on the main just
    fetched, with a temporary index, and pushed by its sha. So the checkout's branch, files, index and unpushed commits
    play no part, and a rejected push leaves nothing behind: the next attempt reads and commits again on the new main."""
    def git(*a, **kw):
        r = claim_git(top, *a, **kw)
        if r.returncode:
            sys.exit(f"{cmd}: {f'not known if {done}, run it again with the same id' if tried else f'nothing {done}'}, "
                     f"git {a[0]} failed: {' '.join(r.stderr.split())}")  # `tried`: a push whose answer was lost may have landed
        return r.stdout.strip()
    top, tried, refused = cwd, None, ""
    prefix = git("rev-parse", "--show-prefix").rstrip("/")
    top = git("rev-parse", "--show-toplevel")
    for _ in range(PUSH_ATTEMPTS):
        base = fetch_main(git)
        if base == tried:  # not a race: a hook, a permission, the network
            sys.exit(f"{cmd}: nothing {done}, push refused: {refused}")
        with tempfile.TemporaryDirectory() as tmp:
            code, line, files, message = build(top, base, prefix, tmp)
            if code or not files:
                return code, line if code else line + claim_take(top, base)
            env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
            git("read-tree", base, env=env)
            for path, src in sorted(files.items()):
                blob = git("hash-object", "-w", "--no-filters", src)
                git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
            commit = git("commit-tree", "--no-gpg-sign", "-p", base, "-m", message, git("write-tree", env=env))
        push = claim_git(top, "push", "-q", "--no-follow-tags", "origin", f"{commit}:refs/heads/main")
        if push.returncode == 0:
            return 0, line + claim_take(top, commit)
        tried, refused = base, " ".join(push.stderr.split())
    sys.exit(f"{cmd}: main moved during each of {PUSH_ATTEMPTS} attempts: run it again with the same id")


def fetch_main(git):
    """The sha of origin's main, fetched. No tracking ref is written: sessions that fetch at the same time in one clone
    would fail on its lock."""
    base = git("ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]
    git("fetch", "-q", "--refmap=", "--no-tags", "--no-write-fetch-head", "origin", "refs/heads/main")
    return base


def files_of(top, rev, cmd):
    """(paths of commit `rev`, a function that reads one of them, None for a path it does not have)."""
    listing = claim_git(top, "ls-tree", "-r", "-z", "--name-only", rev)
    tracked = set(listing.stdout.split("\0"))

    def read(path):  # a file that main has but git cannot read must not pass for a missing one: it would be emptied
        data = git_show(top, rev, path) if path in tracked else None
        if listing.returncode or (data is None and path in tracked):
            sys.exit(f"{cmd}: cannot read {path} of origin's main: run it again with the same id")
        return data
    return tracked, read


def claim_git(cwd, *a, env=None):
    """One git call: English messages, no prompt, no identity guessed from the host name."""
    return subprocess.run(["git", "-C", cwd, "-c", "user.useConfigOnly=true", *a], capture_output=True, text=True,
                          env={**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0", **(env or {})})


def claim_record(args, top, rev, prefix, tmp):
    """(record already held or "", cause or entry, file name, copy of the state directory): the state directory of
    commit `rev` copied under `tmp`, with the claim written in the copy when no record is held. The directories that
    share its decisions (inherit_decisions_from, either way) are read too: the site shows their copies as one. Two that inherit
    from the same third one do not see each other."""
    import contextlib
    import io
    parent, name = os.path.split(prefix)
    tracked, read = files_of(top, rev, "claim")

    def copy(name, names=("scan.json", "manual.json", "causes.json")):
        ns = argparse.Namespace(dir=os.path.join(tmp, "scan", name), repo=None)
        os.makedirs(ns.dir)
        for n in names:
            data = read(f"{parent}/{name}/{n}")
            if data is not None:
                with open(p(ns, n), "wb") as f:
                    f.write(data)
        return ns

    def backlog_of(ns):
        load_repo_config(ns)
        ensure_out(ns)
        return jload(outp(ns, "backlog.json"), {})

    def other(boards):  # a record that is not the one asked for
        return next((b for b in boards if b not in (None, "", args.board)), "")
    entry = "#" in args.what  # an entry id is `key#sig`; a cause slug has no `#`
    inputs = [REPORT_INPUTS] if entry else []
    ns = copy(name, *inputs)
    vars(ns).update(dict.fromkeys(("status", "owner", "override", "notes", "append_notes", "cause", "fixed_by", "merged_at",
                                   "fix_commit", "all_sigs", "title", "mechanism", "fix_idea", "ticket", "evidence")),
                    slug=args.what, board=args.board)
    if not os.path.exists(p(ns, "scan.json")):
        sys.exit(f"claim: nothing claimed, {prefix} is not a scan directory on origin's main")
    sib = os.path.basename(sibling_dir(ns) or "")
    sib_ns = copy(sib, *inputs) if sib else None
    heirs = [copy(d) for d in sorted(x.split("/")[-2] for x in tracked if re.fullmatch(re.escape(parent) + "/[^/]+/scan.json", x))
             if json.loads(read(f"{parent}/{d}/scan.json")).get("inherit_decisions_from") == name and d not in (name, sib)]
    causes, kin = load_causes(ns), [k for k in (ns, sib_ns, *heirs) if k]
    with contextlib.redirect_stderr(io.StringIO()):
        if not entry:
            if args.what not in causes:
                sys.exit(f"claim: nothing claimed, {prefix}/causes.json on origin's main has no cause {args.what}")
            manuals = [jload(p(k, "manual.json"), {}) or {} for k in kin]
            members = {i for man in manuals for i, m in man.items() if m.get("cause") == args.what}
            held = causes[args.what].get("board") or other(
                [(load_causes(k).get(args.what) or {}).get("board") for k in kin]
                # a member claimed on its own, before it joined the cause or in a directory that shares decisions
                + [man[i].get("board") for man in manuals for i in sorted(members & set(man))
                   if man[i].get("status", "new") in OPEN_STATUSES])
            if not held and sib and args.what in load_causes(sib_ns):  # its card is the one the site shows
                sys.exit(f"claim: nothing claimed, cause {args.what} is in {sib}: claim it there")
            if not held:
                cmd_cause(ns)
            return held, args.what, "causes.json", ns.dir
        backlog = backlog_of(ns)
        try:
            hits = [args.what] if args.what in backlog else [k for k in sorted(backlog) if re.search(args.what, k)]
        except re.error as ex:
            sys.exit(f"claim: nothing claimed, {args.what!r} is no entry id and no regex: {ex}")
        if len(hits) != 1:
            sys.exit(f"claim: nothing claimed, {args.what!r} must select one entry, got {len(hits)}: {hits[:5]}")
        eid = hits[0]
        copies = [(name, backlog[eid], causes)]
        for h in heirs:  # the decision an heir took itself on this entry
            m = (jload(p(h, "manual.json"), {}) or {}).get(eid) or {}
            if m.get("status", "new") in OPEN_STATUSES:
                copies.append((os.path.basename(h.dir), m, load_causes(h)))
        held = effective_board(backlog[eid], causes) or other([effective_board(m, cs) for _, m, cs in copies])
        if not held:
            for d, m, cs in copies:
                if m.get("cause") in cs:
                    sys.exit(f"claim: nothing claimed, {eid} belongs to cause {m['cause']} ({d}): claim the cause")
            if sib and eid in backlog_of(sib_ns):  # its copy is the one the site shows
                sys.exit(f"claim: nothing claimed, {eid} is in {sib} too: claim it there")
            load_repo_config(ns)
            ns.match = "^" + re.escape(eid) + "$"
            cmd_annotate(ns)
        return held, eid, "manual.json", ns.dir


def claim_take(top, commit):
    """Fast-forward the checkout's branch to main, which now holds the commit. "" when done, else why not: it is
    published all the same. Never a real merge: when another git process holds the index lock, git leaves one half
    done (MERGE_HEAD with the old files), and the next commit of any session there would undo main's changes."""
    def git(*a):
        return claim_git(top, *a)
    why = ""
    if git("symbolic-ref", "-q", "HEAD").returncode:
        why = "detached HEAD"
    elif git("merge-base", "--is-ancestor", commit, "HEAD").returncode:
        if git("merge-base", "--is-ancestor", "HEAD", commit).returncode:
            why = "its branch has commits of its own"
        else:
            r = git("merge", "-q", "--ff-only", "--no-autostash", commit)
            # first paragraph only: for a held lock, the next one tells the reader to delete it
            why = " ".join(r.stderr.split("\n\n")[0].split()) or "git merge failed" if r.returncode else ""
    return f"; checkout not updated: {why}" if why else ""


LOG_ROW = re.compile(r"^\| *([a-z]+-\d+(?:-[a-z0-9]+)*) *\|", re.M)  # a fix-log line: a table row that starts with a board id


def record_num(i):
    """fix-47 for fix-47 and fix-47-82: the records of one fix, one per pull request."""
    return re.match(r"[a-z]+-\d+", i).group(0)


def cmd_close(args, here=None):
    """Mark the entries of merged fixes `fixed` on origin's main, with their pull request and merge commit, or list the
    records not closed. Prints one line, then one per entry that needs a look."""
    line, notes = close(args, here or os.path.dirname(os.path.abspath(__file__)))
    print("\n".join([line, *notes]))


def close(args, here):
    """(line, further lines) of cmd_close. Entries: those of status fix-proposed, which the fixer set on what its fix
    covers, held by the record (their own `board`, else their cause's). When the fix has other records, one per pull
    request, an entry held through its cause alone is only named: nothing says which of them fixed it."""
    bad = [i for i in args.ids + (args.others or []) if not BOARD_ID.fullmatch(i)]
    if bad:
        sys.exit(f"close: {bad[0]!r} is no board record id, e.g. fix-12, ux-03 or fix-02-sqlcommon")
    one = [o for o in ("pr", "also", "log", "log_file", "fixed_by", "merged_at", "fix_commit") if getattr(args, o)]
    if one and (len(args.ids) > 1 or args.list):
        sys.exit(f"close: --{one[0].replace('_', '-')} goes with one id, without --list")
    if (args.merged_at or args.fix_commit) and not args.fixed_by or args.fixed_by and not args.merged_at:
        sys.exit("close: --fixed-by, --merged-at and --fix-commit go together (--fix-commit may be absent)")
    if args.merged_at and not re.match(r"\d{4}-\d\d-\d\d(T|$)", args.merged_at):
        sys.exit(f"close: --merged-at {args.merged_at!r} is not an ISO 8601 date")
    wrong = [x for x in args.fix_commit or [] if not re.fullmatch(r"[^=]+=[0-9a-f]{7,40}", x)]
    if wrong:
        sys.exit(f"close: --fix-commit {wrong[0]!r} is not BRANCH=SHA")
    log_check("close", args, args.ids[0])
    try:
        also = re.compile(args.also) if args.also else None
    except re.error as ex:
        sys.exit(f"close: --also {args.also!r} is no regex: {ex}")
    notes, merges = [], {}

    def build(top, base, prefix, tmp):
        tracked, read = files_of(top, base, "close")
        states = close_states(tracked, read, prefix)
        prs = json.loads(read(f"{prefix}/pull-requests.json") or "{}")
        rows = claim_git(top, "grep", "-hE", r"^\| *[a-z]+-[0-9]", base, "--", "*.md")
        if rows.returncode > 1:
            sys.exit(f"close: nothing closed, git grep failed: {' '.join(rows.stderr.split())}")
        logged = set(LOG_ROW.findall(rows.stdout))
        known = {r for st in states.values() for _, r, _ in st["held"].values()} | {
            c.get("board") for st in states.values() for c in st["causes"].values()} | set(prs) | logged | set(
            args.ids) | set(args.others or [])
        notes.clear()
        if args.list:
            for i in args.ids:
                mark, ask, _, halves = close_entries(states, i, known)
                why = [f"entries fix-proposed: {len(mark)}"] * bool(mark) + [
                    f"entries to attribute to {' or '.join(sorted({i} | halves))} (--also): {len(ask)}"] * bool(ask) + [
                    "no fix-log row"] * (i not in logged)
                if why:
                    notes.append(f"{i}: {', '.join(why)}")
            return 0, f"not closed: {len(notes)} of {len(args.ids)}", {}, ""
        done, changed, picked, unsure = [], set(), [], False
        for i in args.ids:
            merges[i] = merge = merges.get(i) or close_merge(args, i, prs)
            mark, ask, rest, halves = close_entries(states, i, known)
            if also:
                pool = [(d, e) for d, st in states.items() for e, (_, r, _) in st["held"].items() if r == i or r in halves]
                extra = [x for x in pool if also.search(x[1]) and x not in mark]
                if not extra:
                    sys.exit(f"close: nothing closed, --also {args.also!r} selects no other entry of {' or '.join(sorted({i} | halves))}")
                ask, rest = [x for x in ask if x not in extra], [x for x in rest if x not in extra]
            else:
                extra = []
            count, repos = len(picked), {states[d]["scan"].get("repo", DEFAULT_REPO).lower() for d, _ in mark + extra}
            if not merge["repo"] and len(repos) > 1:
                sys.exit(f"close: nothing closed, {i} has entries of {' and '.join(sorted(repos))}: --pr says which one the merge is in")
            for d, e in mark + extra:
                scanned = states[d]["scan"].get("repo", DEFAULT_REPO)
                if merge["repo"] and merge["repo"].lower() != scanned.lower():
                    notes.append(f"left open, {d} scans {scanned}, not {merge['repo']}: {e}")
                    continue
                picked.append((d, e, merge["at"], (d, e) in extra))
                if close_entry(states[d]["manual"][e], merge, e):
                    changed.add(d)
            unsure = unsure or bool(ask)
            notes.extend(f"left open, {i} or {' or '.join(sorted(halves))}? (--also): {d} {e}" for d, e in ask)
            notes.extend(f"left open, {states[d]['manual'][e].get('status', 'new')}: {d} {e}" for d, e in rest)
            for d, st in states.items():
                for e, (own, r, status) in st["held"].items():
                    fb = st["manual"][e].get("fixed_by") or {}
                    if (halves and not own and status == "fixed" and (r == i or r in halves) and fb.get("pr") not in (None, merge["pr"])
                            and not set(merge["commits"].items()) <= set((fb.get("commits") or {}).items())):
                        notes.append(f"fixed by #{fb['pr']} only (--also if it needed {merge['name']} too): {d} {e}")
            if i not in logged and not args.log:
                notes.append(f"no fix-log row: {i}")
            done.append(f"{i} ({merge['name']}, entries: {len(picked) - count})")
        late = close_late(states, read, prefix, picked, tmp)
        held_back = [f"{d} {e} ({day})" for d, e, day, chosen in late if chosen]
        if held_back:
            sys.exit(f"close: nothing closed, --also takes no entry that failed after the merge day: {', '.join(held_back)}")
        notes.extend(f"failed after the merge, last on {day}: {d} {e}" for d, e, day, _ in late)
        files = {}
        for d in changed:
            files[f"{prefix}/{d}/manual.json"] = path = os.path.join(tmp, "new", d, "manual.json")
            jdump(path, states[d]["manual"])
        files.update(log_files(args, args.ids[0], read, tmp, "close"))
        return (0, f"{'closed' if files else 'not closed' if unsure else 'nothing to close'}: {', '.join(done)}", files,
                f"[A] {', '.join(args.ids)} closed")  # no pull request there: it would post a mention upstream
    _, line = commit_on_main(here, "close", "closed", build)
    return line, notes


def close_states(tracked, read, parent):
    """{state directory of the commit: its scan.json, manual.json and causes (over the sibling's), and `held`: entry id ->
    (own board, record that holds the entry, status)}."""
    def load(d, n):
        return json.loads(read(f"{parent}/{d}/{n}") or "{}")
    dirs = sorted(x.split("/")[-2] for x in tracked if re.fullmatch(re.escape(parent) + "/[^/]+/scan.json", x))
    states = {d: {n: load(d, f"{f}.json") for n, f in (("scan", "scan"), ("manual", "manual"), ("own", "causes"))} for d in dirs}
    for st in states.values():
        st["causes"] = {**states.get(st["scan"].get("inherit_decisions_from"), {}).get("own", {}), **st["own"]}
        st["held"] = {}
        for e, m in st["manual"].items():
            own = m.get("board") or ""
            holder = own or (st["causes"].get(m.get("cause") or "") or {}).get("board") or ""
            if holder:
                st["held"][e] = (own, holder, m.get("status", "new"))
    return states


def close_entries(states, i, known):
    """(entries record `i` closes, entries to attribute to one of the fix's records, its other open entries, the fix's
    other records). `known`: ids seen in the repository or given; the notes of the entries may name more."""
    held = [(d, e, *v) for d, st in states.items() for e, v in st["held"].items() if BOARD_ID.match(v[1])
            and record_num(v[1]) == record_num(i)]
    said = re.compile(re.escape(record_num(i)) + r"(?:-[a-z0-9]+)*\b")
    halves = {x for x in known if x and BOARD_ID.match(x) and record_num(x) == record_num(i)}
    halves |= {x for d, e, *_ in held for x in said.findall(states[d]["manual"][e].get("notes") or "")}
    halves.discard(i)
    mark, ask, rest = [], [], []
    for d, e, own, holder, status in held:
        if status == "fix-proposed" and halves and not own:
            ask.append((d, e))
        elif holder == i and status in OPEN_STATUSES:
            (mark if status == "fix-proposed" else rest).append((d, e))
    return mark, ask, rest, halves


def close_merge(args, i, prs):
    """The merge that fixed record `i`: {repo ("" when not known), pr, at, commits, name}."""
    ref = args.pr or prs.get(i) or ""
    if ref and not PR_REF.match(ref):
        sys.exit(f"close: {ref!r} is no pull request, e.g. owner/repo#123")
    gitlab = re.match(r"https://[^/]+/(.+?)/-/merge_requests/", ref)
    repo = gitlab.group(1) if gitlab else ref.split("#")[0]
    if args.fixed_by:
        commits = {b: sha[:11] for b, _, sha in (x.partition("=") for x in args.fix_commit or [])}
        return {"repo": repo, "pr": args.fixed_by, "at": args.merged_at, "commits": commits, "name": f"#{args.fixed_by}"}
    if gitlab:
        sys.exit(f"close: nothing closed, {i} is on a GitLab: give --fixed-by <issue number>, --merged-at and --fix-commit")
    if not ref:
        sys.exit(f"close: nothing closed, pull-requests.json has no {i}: give --pr <owner/repo#N>")
    try:
        pr = json.loads(gh("repos/{}/pulls/{}".format(*ref.split("#"))))
    except (RuntimeError, OSError) as ex:  # OSError: no gh
        sys.exit(f"close: nothing closed, {ref} cannot be read ({' '.join(str(ex).split())}): give --fixed-by, --merged-at "
                 "and --fix-commit")
    if not pr.get("merged_at"):
        sys.exit(f"close: nothing closed, {ref} is not merged ({pr.get('state')}): --pr names the one that replaced it")
    return {"repo": repo, "pr": pr["number"], "at": pr["merged_at"], "commits": {pr["base"]["ref"]: pr["merge_commit_sha"][:11]},
            "name": ref}


def close_entry(m, merge, eid):
    """Mark one manual.json entry fixed; True when it changed. An entry the fix's other pull request has already fixed
    keeps that number and takes this commit too."""
    before = json.dumps(m, sort_keys=True)
    old = m.get("fixed_by") or {}
    if m.get("status") == "fixed" and old:
        commits = dict(old.get("commits") or {})
        for b, sha in merge["commits"].items():
            was = commits.setdefault(b, sha)  # an older record may hold a shorter sha, or the head commit of the same request
            if old.get("pr") != merge["pr"] and not (was.startswith(sha) or sha.startswith(was)):
                sys.exit(f"close: nothing closed, {eid} already has the fix {commits[b]} on {b}, not {sha}")
        m["fixed_by"] = {**old, "commits": commits}
    else:
        m.update(status="fixed", fixed_by={"pr": merge["pr"], "merged_at": merge["at"], "commits": merge["commits"]})
        m.pop("regressed_runs", None)  # those of an older fix
    return json.dumps(m, sort_keys=True) != before


def close_late(states, read, parent, picked, tmp):
    """[(directory, entry, day of the last failure, chosen by --also)] for the entries that failed after the day of the
    merge, on a branch in scope; the copies a directory takes from this one's decision count."""
    want = {}
    for d, e, at, chosen in picked:
        for x, st in states.items():
            if x == d or st["scan"].get("inherit_decisions_from") == d and not has_decision(st["manual"].get(e) or {}):
                want.setdefault(x, {})[e] = (at, chosen)
    late = []
    for d, entries in sorted(want.items()):
        ns = argparse.Namespace(dir=os.path.join(tmp, "late", d))
        os.makedirs(ns.dir)
        for n in ("scan.json", "failures.jsonl", "runs.jsonl"):
            with open(p(ns, n), "wb") as f:
                f.write(read(f"{parent}/{d}/{n}") or b"")
        load_repo_config(ns)
        skip, last = states[d]["scan"].get("out_of_scope_branches", []), {}
        for r in load_failures(ns):
            e = f"{r['key']}#{r['sig']}"
            if e in entries and r["date"][:10] > entries[e][0][:10] and not out_of_scope(skip, r["branch"], r.get("base")):
                last[e] = max(last.get(e, ""), r["date"][:10])
        late += [(d, e, day, entries[e][1]) for e, day in sorted(last.items())]
    return late


def log_check(cmd, args, i):
    """Stop on --log and --log-file values that cannot be the fix-log row of record `i`."""
    if bool(args.log) != bool(args.log_file):
        sys.exit(f"{cmd}: --log and --log-file go together")
    if args.log_file and (os.path.isabs(args.log_file) or ".." in args.log_file.split("/") or not args.log_file.endswith(".md")):
        sys.exit(f"{cmd}: --log-file is a Markdown file, by its path from the repository's root")
    if args.log and i not in LOG_ROW.findall(args.log):
        sys.exit(f"{cmd}: --log has no table row that starts with | {i} |")
    hits = private_texts(args.log or "")
    if hits:
        sys.exit(f"{cmd}: private text in --log: {hits[0][1]}")


def log_files(args, i, read, tmp, cmd):
    """{path of the fix log: file with the row of record `i` added}; empty with no --log, or when it has the row."""
    if not args.log:
        return {}
    old = read(args.log_file)
    new = log_insert(old.decode("utf-8") if old is not None else None, i, args.log, args.log_file, cmd)
    if new is None:
        return {}
    path = os.path.join(tmp, "log.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)
    return {args.log_file: path}


def log_insert(text, i, row, path, cmd="close"):
    """The fix log with the row of record `i` in its place, ids descending; None when it has one. No file yet: `row` is
    its whole text."""
    def rank(x):
        return int(re.search(r"\d+", x).group(0)), x
    if text is None:
        if not re.search(r"^\|[ :|-]+\|\s*$", row, re.M):
            sys.exit(f"{cmd}: nothing written, main has no {path}: check the path, or give --log the whole text of a new file, "
                     "table header included")
        return row.rstrip("\n") + "\n"
    if i in LOG_ROW.findall(text):
        return None
    row = row.strip()
    if "\n" in row:
        sys.exit(f"{cmd}: nothing written, {path} exists: --log is its one new row")
    lines = text.splitlines()
    rows = [(n, m.group(1)) for n, m in enumerate(map(LOG_ROW.match, lines)) if m]
    at = next((n for n, x in rows if rank(x) < rank(i)), rows[-1][0] + 1 if rows else next(
        (n + 1 for n, x in enumerate(lines) if re.fullmatch(r"\|[ :|-]+\|\s*", x)), None))
    if at is None:
        sys.exit(f"{cmd}: nothing written, {path} has no table")
    return "\n".join([*lines[:at], row, *lines[at:]]) + "\n"


def cmd_release(args, here=None):
    """Take a board record off its causes and open entries on origin's main, so that another fixer can claim them. Prints one
    line, then one per entry that needs a look."""
    line, notes = release(args, here or os.path.dirname(os.path.abspath(__file__)))
    print("\n".join([line, *notes]))


def release(args, here):
    """(line, further lines) of cmd_release: the inverse of `claim`, for a fix that ended with nothing merged. A closed entry
    (fixed, wontfix, not-flaky) keeps the record: it says what was decided."""
    import datetime as dt
    i, why = args.id, " ".join((args.why or "").split())
    if not BOARD_ID.fullmatch(i):
        sys.exit(f"release: {i!r} is no board record id, e.g. fix-12, ux-03 or fix-02-sqlcommon")
    if not why:
        sys.exit("release: --why says in one line what was tried and why it ended")
    hits = private_texts([why, args.branch or ""])
    if hits:
        sys.exit(f"release: private text in --why or --branch: {hits[0][1]}")
    log_check("release", args, i)
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    said = f"earlier attempt {i}{f' (branch {args.branch})' if args.branch else ''}, released: {why}"
    notes = []

    def build(top, base, prefix, tmp):
        tracked, read = files_of(top, base, "release")
        states, files, freed, entries = close_states(tracked, read, prefix), {}, set(), 0
        notes.clear()

        def put(d, name, value):
            files[f"{prefix}/{d}/{name}"] = path = os.path.join(tmp, "new", d, name)
            jdump(path, value)
        for d, st in states.items():
            slugs = [s for s, x in st["own"].items() if x.get("board") == i]
            for s in slugs:
                st["own"][s].update(board="", evidence=[*(st["own"][s].get("evidence") or []), f"{day}: {said}"])
            if slugs:
                freed.update(slugs)
                put(d, "causes.json", st["own"])
        for d, st in states.items():
            mine = [e for e, (_, holder, status) in st["held"].items() if holder == i and status in OPEN_STATUSES]
            for e in mine:
                m = st["manual"][e]
                m.pop("board", None)
                if m.get("status") == "fix-proposed":
                    m["status"] = "triaged"
                m["notes"] = f"{m['notes']}\n{day}: {said}" if m.get("notes") else f"{day}: {said}"
                if m.get("cause") not in st["causes"]:
                    notes.append(f"no cause, so no card in To fix (annotate --cause): {d} {e}")
            if mine:
                entries += len(mine)
                put(d, "manual.json", st["manual"])
            notes.extend(f"still held by {holder}: {d} {e}" for e, (own, holder, status) in st["held"].items()
                         if own and holder != i and status in OPEN_STATUSES and st["manual"][e].get("cause") in freed)
        files.update(log_files(args, i, read, tmp, "release"))
        return (0, f"released: {i} (causes: {len(freed)}, entries: {entries})" if freed or entries else
                f"nothing to release: {i} holds no cause and no open entry", files, f"[A] {i} released")
    _, line = commit_on_main(here, "release", "released", build)
    return line, notes


def cmd_fix_states(args, here=None):
    """Write fix-states.json, the coarse state of every board record, on origin's main. Prints one line, then one per
    record that ended unmerged and still holds open entries: decide them (`release`, `close --pr`, or a verdict)."""
    line, notes = write_fix_states(args, here or os.path.dirname(os.path.abspath(__file__)))
    print("\n".join([line, *notes]))


def read_stages(path):
    """{board id: {"stage", "draft", "other_pr_url"}} from the saved answer of a query of all the board's records (one JSON
    document per line, {"id", "data": {...}}; other lines are left out), or from a JSON object {id: the same fields}."""
    with open(path, encoding="utf-8") as f:
        text = f.read()

    def parsed(x):
        try:
            return json.loads(x)
        except ValueError:
            return None
    whole = parsed(text)
    if not (isinstance(whole, dict) and whole and all(isinstance(v, dict) and "stage" in v for v in whole.values())):
        docs = [x for x in map(parsed, text.splitlines()) if isinstance(x, dict) and isinstance(x.get("data"), dict) and x.get("id")]
        whole = {x["id"]: x["data"] for x in docs}
    return {i: {k: v.get(k) or "" for k in ("stage", "draft", "other_pr_url")} for i, v in whole.items()}


def fix_state(rec):
    """The STAGE_STATES value of a board record {"stage", "draft"}: an open pull request that is a draft is `draft`."""
    state = STAGE_STATES[rec["stage"]]
    return "draft" if state == "open" and rec["draft"] is True else state


def pr_ref(url):
    """A pull request's address as pull-requests.json writes it (PR_REF), "" when it is not one."""
    m = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9]\d*)/?", str(url or ""))
    ref = f"{m[1]}#{m[2]}" if m else str(url or "").strip()
    return ref if PR_REF.match(ref) else ""


def write_fix_states(args, here):
    """(line, further lines) of cmd_fix_states. Every record is needed: one left out would show as if it had no state."""
    import datetime as dt
    stages = read_stages(args.records)
    if not stages:
        sys.exit(f"fix-states: nothing written, {args.records} holds no board record")
    bad = sorted(f"{i} ({x['stage'] or 'no stage'})" for i, x in stages.items() if not BOARD_ID.match(i) or x["stage"] not in STAGE_STATES)
    if bad:
        sys.exit(f"fix-states: nothing written, not a board id with a known stage: {', '.join(bad)}")
    new = {"read_on": dt.datetime.now(dt.timezone.utc).date().isoformat(),
           "states": {i: fix_state(x) for i, x in sorted(stages.items())}}
    theirs = {i: pr_ref(x["other_pr_url"]) for i, x in sorted(stages.items()) if x["stage"] == "already-open"}
    if any(theirs.values()):  # public addresses; anything else the field holds stays on the board
        new["theirs"] = {i: x for i, x in theirs.items() if x}
    notes = []

    def build(top, base, prefix, tmp):
        tracked, read = files_of(top, base, "fix-states")
        old, prs = (json.loads(read(f"{prefix}/{n}") or "{}") for n in ("fix-states.json", "pull-requests.json"))
        missing = sorted((set(old.get("states") or {}) | set(prs)) - set(stages))
        if missing:
            sys.exit(f"fix-states: nothing written, not all the board's records: {', '.join(missing)} missing. Query them all, with no "
                     "filter; for a record deleted from the board, delete its line in fix-states.json and pull-requests.json first")
        open_ = collections.Counter(holder for st in close_states(tracked, read, prefix).values()
                                    for _, holder, status in st["held"].values() if status in OPEN_STATUSES)
        notes[:] = [f"ended ({stages[i]['stage']}), entries still open: {i} ({n})" for i, n in sorted(open_.items())
                    if new["states"].get(i) in ("closed", "already-fixed", "dropped")]
        notes.extend(f"ended ({stages[c['board']]['stage']}), still holds a red branch's cause: {c['board']} ({d}/{s})"
                     for d, st in close_states(tracked, read, prefix).items() for s, c in sorted(st["own"].items())
                     if c.get("lead") and new["states"].get(c.get("board")) in ("closed", "already-fixed", "dropped"))
        notes.extend(f"no line in pull-requests.json: {i} ({stages[i]['stage']}): the site shows its fix as someone else's"
                     for i, x in new["states"].items() if x in ("open", "draft", "merged") and i not in prs)
        if old == new:
            return 0, "fix-states: up to date", {}, ""
        path = os.path.join(tmp, "fix-states.json")
        jdump(path, new)
        return 0, f"fix-states: {len(stages)} records written", {f"{prefix}/fix-states.json": path}, "[A] Fix states read from the board"
    _, line = commit_on_main(here, "fix-states", "written", build)
    return line, notes


# ---------------------------------------------------------------- holds
HOLD_AT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z")  # a board document's `hold_at`, a UTC time
HOLD_KEY = re.compile(r'"on_hold"\s*:\s*"[^"\\]*"\s*,\s*')


def on_hold(d):
    """The day the user put the repository of state directory `d` on hold (scan.json `on_hold`), "" when it is not."""
    return (jload(os.path.join(d, "scan.json"), {}) or {}).get("on_hold") or ""


def is_named(scan, only):
    """A scan.json's repository, its short name or its stack is among the names `only`."""
    repo = scan.get("repo") or DEFAULT_REPO
    return bool({repo, repo.split("/")[-1], scan.get("stack")} & set(only))


def with_hold(text, day):
    """The text of a scan.json with `on_hold` set to `day`, or without it when `day` is "", every other byte kept. The key goes
    first in the file: the nightly scan rewrites the last ones, and gives up its push on a conflict there."""
    new = HOLD_KEY.sub("", text)
    if day:
        m = re.match(r"\s*\{(\s*)", new)
        if not m:
            return None
        new = f'{new[:m.end()]}"on_hold": {json.dumps(day)},{m.group(1) or " "}{new[m.end():]}'
    want = {k: v for k, v in json.loads(text).items() if k != "on_hold"}
    return new if json.loads(new) == ({**want, "on_hold": day} if day else want) else None


def cmd_holds(args, here=None):
    """Copy the board's holds (`hold_at` of data/flaky/repos) into scan.json on origin's main, then print them. The reason is
    never read further than this file: the repository may be public."""
    line, notes = write_holds(args, here or os.path.dirname(os.path.abspath(__file__)))
    print("\n".join([line, *notes]))


def write_holds(args, here):
    """(line, further lines) of cmd_holds: one line per repository on hold, those without a scan directory too, then what was
    left as it is. A repository the file does not hold keeps its flag: a page cut short must not resume it."""
    docs, odd = {}, []
    with open(args.repos, encoding="utf-8") as f:
        for row in f:
            try:
                x = json.loads(row)
            except ValueError:
                continue
            x = x.get("data") if isinstance(x, dict) else None
            if not isinstance(x, dict) or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)+", str(x.get("repo") or "")):
                continue
            at = x.get("hold_at") or ""
            if at and not (isinstance(at, str) and HOLD_AT.fullmatch(at)):
                odd.append(x["repo"])
            else:
                docs[x["repo"]] = at[:10]
    if not docs:
        sys.exit(f"holds: nothing written, {args.repos} holds no repository document of the board")
    notes = []

    def build(top, base, prefix, tmp):
        tracked, read = files_of(top, base, "holds")
        files, dirs, held, kept, done = {}, collections.defaultdict(list), dict(docs), [], [0, 0]
        for path in sorted(tracked):
            m = re.fullmatch(re.escape(prefix) + r"/([^/]+)/scan\.json", path)
            if not m:
                continue
            text = read(path).decode("utf-8")
            scan = json.loads(text)
            repo, day = scan.get("repo") or DEFAULT_REPO, scan.get("on_hold") or ""
            dirs[repo].append(m.group(1))
            if repo not in docs:
                if day:
                    held[repo] = day
                    kept.append(repo)
                continue
            if day == docs[repo]:
                continue
            new = with_hold(text, docs[repo])
            if new is None:
                sys.exit(f"holds: nothing written, on_hold cannot be changed alone in {path}")
            files[path] = os.path.join(tmp, m.group(1) + ".json")
            with open(files[path], "w", encoding="utf-8", newline="") as f:
                f.write(new)
            done[not docs[repo]] += 1
        notes[:] = [f"on hold: {repo} since {day} ({', '.join(dirs[repo]) or 'no scan directory'})" for repo, day in sorted(held.items()) if day]
        notes.extend(f"left as it is, no board document read: {repo}" for repo in sorted(set(kept) - set(odd)))
        notes.extend(f"left as it is, hold_at is not a UTC time: {repo}" for repo in sorted(odd))
        if not files:
            return 0, "holds: up to date", {}, ""
        return 0, f"holds: {done[0]} directories put on hold, {done[1]} resumed", files, "[A] Repositories on hold read from the board"
    _, line = commit_on_main(here, "holds", "written", build)
    return line, notes


# ---------------------------------------------------------------- seen / backfill
def entry_line(e):
    occ = e["occurrences"]
    dates = sorted(o["date"] for o in occ) or ["?"]
    fb = e.get("fixed_by") or {}
    fix = f" fixed_by=#{fb['pr']}" if fb.get("pr") else ""
    opn = (e.get("fix_check") or {}).get("open_branches")
    return (f"{e['id']} | {e.get('classification_override') or e['classification']} | {e.get('status', 'new')}{fix}"
            f"{' open_on=' + ','.join(opn) if opn else ''} | first {dates[0]} | last {dates[-1]} | {len(occ)} occ")


def cmd_seen(args):
    """Answer: run already classified? / error already seen? / already fixed?"""
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    ledger = load_ledger(args)
    if args.run:
        r = ledger.get(args.run)
        print(f"run {args.run}: " + (f"in runs.jsonl ({r['branch']} {r['sha']} {r['date']}, "
                                      f"{len(r['parsed_job_ids'])} parsed / {len(r['unattributed_job_ids'])} unattributed jobs)"
                                      if r else "NOT in runs.jsonl (not processed yet)"))
    broken = {b["run_id"]: b for b in (jload(outp(args, "broken_runs.json"), {}) or {}).get("runs", [])}
    for rid in [args.run] if args.run else [rid for rid, r in ledger.items() if args.job in (r.get("failed_job_ids") or [])]:
        if rid in broken:
            print(f"run {rid}: left out of the backlog, {broken[rid]['entries']} entries failed in it, more than scan.json "
                  "broken_run_max_entries (out/broken_runs.json)")
    hits = []
    for eid in sorted(backlog):
        e = backlog[eid]
        if args.key and not re.search(args.key, e["key"]):
            continue
        if args.run and not any(o["run_id"] == args.run for o in e["occurrences"]):
            continue
        if args.job and not any(o["job_id"] == args.job for o in e["occurrences"]):
            continue
        if args.excerpt is not None and (e["kind"] in CONSTANT_SIG_KINDS or e.get("sig") != sig_of(e["kind"], args.excerpt)):
            continue
        hits.append(e)
    if args.excerpt is not None and not hits:
        print(f"signature {sig_of('test', args.excerpt)}: never seen")
    for e in hits:
        print(entry_line(e))
        latest = sorted(e["occurrences"], key=lambda o: (o["date"], o["run_id"], o["job_id"]))[-args.occurrences:]
        for o in latest if args.occurrences else ():
            print(f"  {o['date']} {o['branch']} {o['sha'][:10]} run {o['run_id']} job {o['job_id']} {o['job']}")
    if not (args.run or args.job or args.excerpt is not None or args.key):
        sys.exit("give --run, --job, --excerpt and/or --key")


FIX_NOTE = re.compile(r"(?:[Ff]ixed (?:in CI )?by|merged on \S+ by) #(\d+)")


BACKFILL_DAYS = 3  # between a recorded merge date and the date of the merge commit


def cmd_backfill(args):
    """Fill fixed_by {pr, merged_at, commits{branch: sha}} of the entries that record a pull request and no commit: the
    first-parent commit whose title names the number, on the lowest maintained branch of an upstream clone (a message may name
    the pull request of another fix). --from-notes: also the entries with no record whose notes say "fixed by #NNNN"; read them
    after, a triage may have removed a record on purpose. Recorded fields stay; a commit dated over BACKFILL_DAYS from the
    recorded merge is refused. An inherited entry is left to the directory that decided it."""
    import datetime as dt
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}

    def git(*a):
        r = subprocess.run(["git", "-C", args.repo, *a], capture_output=True, text=True)
        return r.stdout.splitlines() if r.returncode == 0 else []
    maintained = re.compile(CFG.get("maintained_branches_regex") or DEFAULT_MAINTAINED)
    there = {x.split("/", 3)[3] for x in git("for-each-ref", "--format=%(refname)", f"refs/remotes/{args.remote}")}
    branches = sorted(({o.get("base") or o["branch"] for e in backlog.values() for o in e["occurrences"]} | set(args.branches)
                       | {b for b in there if maintained.search(b)}) & there, key=lambda b: (branch_version(b), b))
    if not branches:
        sys.exit(f"backfill: {args.repo} has no branch of the remote {args.remote}")
    found, titles = {}, {}
    for eid in with_progress("backfill: entries", sorted(backlog)):
        e = backlog[eid]
        was = e.get("fixed_by") or {}
        if was.get("commits") and not args.refresh or e.get("inherited_from"):
            continue
        m = FIX_NOTE.search(e.get("notes") or "") if args.from_notes else None
        if not (was.get("pr") or m):
            continue
        pr = was.get("pr") or int(m.group(1))
        if pr not in found:
            found[pr] = None
            for b in branches:
                if b not in titles:  # PR number -> its oldest commit, read once a branch
                    titles[b] = {int(n): l.split(" ", 2)[:2] for l in git("log", f"{args.remote}/{b}", "--first-parent", "--format=%H %cI %s")
                                 for n in re.findall(r"#(\d+)", l.split(" ", 2)[2])}
                if pr in titles[b]:
                    sha, date = titles[b][pr]
                    found[pr] = (b, sha[:11], date)
                    break
        if not found[pr]:
            print(f"{eid}: #{pr}: no commit of {args.repo} has it in its title", file=sys.stderr)
            continue
        b, sha, date = found[pr]
        if was.get("merged_at") and abs((dt.date.fromisoformat(date[:10]) - dt.date.fromisoformat(was["merged_at"][:10])).days) > BACKFILL_DAYS:
            print(f"{eid}: #{pr}: {b}={sha} is of {date[:10]}, the recorded merge of {was['merged_at'][:10]}: left out", file=sys.stderr)
            continue
        e["fixed_by"] = {"merged_at": date, **{k: v for k, v in was.items() if v}, "pr": pr, "commits": {b: sha}}
        print(f"{eid}: fixed_by #{pr} {b}={sha}", file=sys.stderr)
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)


def php_method(text, name):
    """The source of the PHP method `name` in `text`, its comment and attributes included, without indentation; None when the file
    does not define it. The first one, when several classes of the file do."""
    lines = (text or "").splitlines()
    at = next((i for i, l in enumerate(lines) if re.search(rf"\bfunction\s+{re.escape(name)}\s*\(", l)), None)
    if at is None:
        return None
    pad, end, doc, opened = re.match(r"\s*", lines[at])[0], at, None, False
    for i in range(at, len(lines)):
        l = lines[i]
        if doc:  # inside a heredoc: its braces are text
            doc = None if re.match(rf"\s*{doc}\b", l) else doc
            continue
        m = re.search(r"<<<\s*[\"']?(\w+)[\"']?\s*$", l)
        doc = m[1] if m else None
        opened = opened or "{" in l
        # the closing brace, a method of one line, or an abstract one
        if l.rstrip() == pad + "}" or i == at and opened and l.count("{") == l.count("}") or not opened and l.rstrip().endswith(";"):
            end = i
            break
    start = at
    while start and lines[start - 1].strip() and not re.match(r"\s*[{}]\s*$|.*;\s*$", lines[start - 1]):
        start -= 1
    return "\n".join(l.strip() for l in lines[start:end + 1])


UPSTREAM_FILES_MAX = 5  # files that define an inherited test method: more, and the name says nothing


def upstream_changes(args, git, remote):
    """The tests of open entries with a cause whose method changed on a maintained branch since their first failure, in a commit that
    no failure of that cause ran with: [{cause, board, test, branch, sha, date, title, last_seen}]. First-parent commits, so a fix
    pushed with no pull request counts. Out-of-scope branches are read too: a fix made there comes up by a merge, whose title
    says nothing; such a merge is left out when the commit it brings was read on its own branch. Not a commit that the notes of
    the entries, or the evidence of the cause, name already. A question, never a verdict: the change may have nothing to do
    with the failure, and a fix of the product or of a helper is not seen. A git command that fails stops it (Git.must): an
    error must not pass for "no change"."""
    import datetime as dt
    scan = jload(p(args, "scan.json"), {}) or {}
    maintained = re.compile(CFG.get("maintained_branches_regex") or DEFAULT_MAINTAINED)
    skip = tuple(scan.get("out_of_scope_branches", []))
    there = git.must("for-each-ref", "--format=%(refname)", f"refs/remotes/{remote}").split()
    branches = sorted((b for b in (x.split("/", 3)[3] for x in there) if maintained.search(b)), key=lambda b: (branch_version(b), b))
    if not branches:
        sys.exit(f"upstream-changes: {args.repo} has no maintained branch of the remote {remote} (--remote)")
    if git.shallow:
        sys.exit(f"upstream-changes: {args.repo} is a shallow clone (git fetch --unshallow)")
    causes, backlog = load_causes(args), jload(outp(args, "backlog.json"), {}) or {}
    onto = {rid: r.get("onto") or "" for rid, r in load_ledger(args).items()}
    created = {rid: r.get("created_at") or "" for rid, r in load_allruns(args).items()}
    tests = {}  # (cause, test) -> its open entries, one per message and data set
    for _, e in sorted(backlog.items()):
        if e["kind"] == "test" and e.get("cause") in causes and e.get("status") in OPEN_STATUSES and "::" in e["key"]:
            tests.setdefault((e["cause"], method_of(e["key"])), []).append(e)
    todo = []  # (one entry, the failures in scope of all, test method, day of the first failure, commits read before)
    for (cause, key), es in sorted(tests.items()):
        occ = [o for e in es for o in in_scope(e, skip)]
        if occ:
            read = re.findall(r"\b[0-9a-f]{7,40}\b", " ".join([e.get("notes") or "" for e in es] + list(causes[cause].get("evidence") or [])))
            todo.append((es[0], occ, key.split("::", 1)[1], min(o["date"][:10] for o in occ), tuple(read)))
    names = sorted({x[2] for x in todo if re.fullmatch(r"\w+", x[2])})
    if not names:
        return []
    changed = {}  # place in todo -> the commits that changed that test, listed or not: a merge that brings one says nothing new
    out, since, below = [], min(x[3] for x in todo), set()  # below: the first-parent commits of the lower branches
    for b in with_progress("upstream-changes: branches", branches):
        ref, defined, commits = f"{remote}/{b}", {}, []
        # one log and one grep for the whole branch: a git call an entry would take minutes
        for block in git.must("log", "--first-parent", "-m", "--no-renames", "--name-only", f"--since={since}T00:00:00Z",
                              "--format=%x00%H %ct %P%n%s", ref).split("\0")[1:]:
            head, title, *paths = block.split("\n")
            sha, when, *parents = head.split()
            if sha in below:
                continue  # before the branches parted
            up = len(parents) > 1 and parents[1] in below
            commits.append((up, sha, parents[0] if parents else "", dt.datetime.fromtimestamp(int(when), dt.timezone.utc).date().isoformat(), title, set(paths)))
        below.update(git.must("rev-list", "--first-parent", ref).split())
        if not commits:
            continue
        for line in git.must("grep", "-E", f"function ({'|'.join(names)}) *\\(", ref, "--", "*.php", none=1).splitlines():
            path, text = line[len(ref) + 1:].split(":", 1)
            for m in re.findall(r"function (\w+) *\(", text):
                defined.setdefault(m, set()).add(path)
        for n, (e, occ, method, first, read) in enumerate(todo):
            files = defined.get(method, set())
            named = {f for f in files if os.path.basename(f) == class_of(e["key"]).split("\\")[-1] + ".php"}
            files = {test_file(e)} & files or named or files
            if not files or len(files) > UPSTREAM_FILES_MAX:
                continue
            for up, sha, parent, date, title, touched in commits:
                if date < first:
                    continue
                before = lambda f: php_method(git.content(parent, f), method) if parent else None  # a root commit has none
                pairs = [(before(f), php_method(git.content(sha, f), method)) for f in sorted(files & touched)]
                gone = [before(g) for g in sorted(touched - files)
                        if g.endswith(".php")] if any(old is None for old, _ in pairs) else []
                if all(old == new or old is None and new in gone for old, new in pairs):  # in gone: a file that moved
                    continue
                if up and any(git.is_ancestor(x, sha) for x in changed.get(n, ())):
                    continue  # merged up, seen on its own branch
                changed.setdefault(n, []).append(sha)
                if any(sha.startswith(x) for x in read):
                    continue
                held = [holds_fix(git, [sha], o, onto.get(o["run_id"]), created.get(o["run_id"])) for o in occ]
                if any(h or h is None and o["date"][:10] > date for h, o in zip(held, occ)):
                    continue  # it failed with that change, or later on a commit the clone does not know
                out.append({"cause": e["cause"], "board": effective_board(e, causes), "test": method_of(e["key"]), "branch": b, "sha": sha[:11],
                            "date": date, "title": title, "last_seen": max(o["date"][:10] for o in occ)})
    return out


def cmd_upstream_changes(args):
    """Print upstream_changes, by cause."""
    ensure_out(args)
    found = sorted(upstream_changes(args, Git(args.repo), args.remote), key=lambda x: (x["cause"], x["sha"], x["test"]))
    by = {}
    for x in found:
        by.setdefault((x["cause"], x["sha"]), []).append(x)
    for xs in by.values():
        x = xs[0]
        print(f"{x['cause']}{' (' + x['board'] + ')' if x['board'] else ''} | {x['branch']} {x['sha']} {x['date']} {x['title']} | "
              f"last failure {max(y['last_seen'] for y in xs)} | {', '.join(y['test'] for y in xs[:3])}{f' and {len(xs) - 3} more' if len(xs) > 3 else ''}")
    print(f"upstream-changes: {len({x['cause'] for x in found})} open causes have a test that changed upstream and has not failed with the change: "
          "read each commit, it may be the fix" if found else "upstream-changes: none", file=sys.stderr)


# ---------------------------------------------------------------- candidates
def kb_patterns(path, section="6"):
    """Rows of the pattern table under the `## <section>. ` heading (see pattern_rows for the files that hold one):
    (first cell, second cell, third cell, literal fragments to look for, line)."""
    if not os.path.exists(path):
        return []
    text = open(path, encoding="utf-8").read()
    m = re.search(rf"^## {re.escape(section)}\. .*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    rows = []
    first = text[:m.start(1)].count("\n") + 1 if m else 0
    for n, line in enumerate(m.group(1).splitlines() if m else [], first):
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", re.sub(r"^\||(?<!\\)\|$", "", line.strip()))]
        if len(cells) < 3 or cells[0] in ("Signature", "") or set(cells[0]) <= set("-"):
            continue
        frags = []
        for f_ in re.findall(r"`([^`]+)`", cells[0]):
            f_ = re.split(r"[\"(]", f_)[0].strip()
            if len(f_) >= 10:
                frags.append(f_)
        rows.append((cells[0], cells[1], cells[2], frags, n))
    return rows


def pattern_rows(kb_path):
    """[(file, kb_patterns row)] of every pattern table: the method's PATTERNS.md (section 1), then the analysis's
    own, next to its KNOWLEDGE.md: section 6 of that file when it has one, and section 1 of each
    targets/<stack>/PATTERNS.md. An analysis keeps its rows in either place, or in both."""
    tables = [(os.path.abspath(default_patterns()), "1"), (kb_path, "6")]
    tables += [(f, "1") for f in sorted(glob.glob(os.path.join(os.path.dirname(kb_path), "targets", "*", "PATTERNS.md")))]
    return [(path, row) for path, section in tables for row in kb_patterns(path, section)]


def pattern_label(path, kb_path):
    """How a brief names a pattern file: targets/<stack>/PATTERNS.md, or the bare name of one at the root."""
    rel = os.path.relpath(path, os.path.dirname(kb_path)).replace(os.sep, "/")
    return rel if rel.startswith("targets/") else os.path.basename(path)


def repro_notes(repro_dir):
    """[(path relative to the KB root, text)] of every repro/<slug>/README.md (long investigation notes)."""
    out_ = []
    for path in sorted(glob.glob(os.path.join(repro_dir, "*", "README.md"))):
        with open(path, encoding="utf-8") as f:
            out_.append((os.path.relpath(path, os.path.dirname(repro_dir)).replace(os.sep, "/"), f.read()))
    return out_


def note_named(first_line, board):
    """Whether the first line of an investigation note names the board record: its whole id (`# fix-12: …`), or `fix #12`,
    an older form of fix-12. The number alone is not enough: every stack has its own 12."""
    ids = [re.escape(board)] + ([rf"fix #0*{board[4:].lstrip('0')}"] if re.fullmatch(r"fix-0*[1-9]\d*", board) else [])
    return bool(board) and bool(re.search(rf"(?<![\w-])(?:{'|'.join(ids)})(?![\w-])", first_line))


def short_component(e):
    comp = e.get("component") or ""
    if CFG.get("component_regex"):
        m = re.search(CFG["component_regex"], e["key"])
        if m:
            return m.group(1)
    m = re.search(r"src/Symfony/(?:Component|Bridge|Bundle|Contracts)/([\w/]+)", comp)
    if m:
        return m.group(1).replace("/", "-")
    m = re.match(r"Symfony\\(?:Component|Bridge|Bundle|Contracts)\\(\w+)", e["key"])
    if m:
        return m.group(1)
    m = re.match(r"Symfony\\UX\\(\w+)", e["key"]) or re.match(r"src/(\w+)/", e["key"])  # symfony/ux packages
    return m.group(1) if m else re.sub(r"\W+", "-", e["key"].split(" ")[0]).strip("-") or "misc"


def test_path(key):
    if " › " in key:  # JS test (Playwright / Vitest): "<file> › <title>"
        return key.split(" › ")[0]
    if "::" not in key:
        return None
    cls = key.split("::")[0]
    for prefix, directory in CFG.get("test_paths", []):
        if cls.startswith(prefix):
            return directory + cls[len(prefix):].replace("\\", "/") + ".php"
    m = re.match(r"Symfony\\UX\\(\w+)\\(?:(.+?)\\)?Tests\\(.+)::", key)  # symfony/ux: src/<Pkg>[/src/<sub>]/tests/...
    if m:
        sub = f"src/{m.group(2).replace(chr(92), '/')}/" if m.group(2) else ""
        return f"src/{m.group(1)}/{sub}tests/{m.group(3).replace(chr(92), '/')}.php"
    return "src/" + cls.replace("\\", "/") + ".php"


def test_file(e):
    """The file of an entry's test: the one its JUnit report names (`component`, GitLab), else test_path's guess."""
    return e.get("component") if on_gitlab() else test_path(e["key"])


# A watch (status triaged, class unknown, no board record) with no failure in the WATCH_DAYS days before scan.json
# `until` leaves the candidates: GitHub keeps job logs about 90 days (PROTOCOL.md section 0, log retention).
WATCH_DAYS = 90


def watch_cutoff(scan):
    """The first day a watch's last failure must reach to stay a candidate: WATCH_DAYS before scan.json `until`
    (the scan's end, so a rebuild on another day files the same way); '' (no expiry) without `until`."""
    import datetime as dt
    until = scan.get("until") or ""
    return (dt.date.fromisoformat(until) - dt.timedelta(days=WATCH_DAYS)).isoformat() if until else ""


def watch_expired(e, occ, cutoff):
    """A watch (status triaged, class unknown, no board record) whose in-scope occurrences `occ` all predate `cutoff`."""
    cls = e.get("classification_override") or e["classification"]
    return bool(cutoff and occ and e.get("status") == "triaged" and cls == "unknown" and not e.get("board")
                and max(o["date"][:10] for o in occ) < cutoff)


def in_scope(e, skip):
    """The entry's occurrences outside the out-of-scope branches (scan.json out_of_scope_branches)."""
    return [o for o in e["occurrences"] if not out_of_scope(skip, o["branch"], o.get("base"))]


def candidate_scopes(e, skip=(), cutoff=""):
    """(scope suffix, occurrences) pairs that make this entry a candidate.
    Occurrences on out-of-scope branches (scan.json out_of_scope_branches) never count. `cutoff`: watch_cutoff."""
    cls = e.get("classification_override") or e["classification"]
    if cls not in TEST_CLASSES + ("unknown",) or e["kind"] in ("infra", "unattributed", "setup", "fatal", "notice"):
        return []
    occ = in_scope(e, skip)
    if not occ or watch_expired(e, occ, cutoff):
        return []
    if e.get("status", "new") in OPEN_STATUSES:
        return [("", occ)]
    opn = [b for b in (e.get("fix_check") or {}).get("open_branches") or [] if b not in skip]
    if opn:
        return [("--open-" + "-".join(opn), [o for o in occ if (o.get("base") or o["branch"]) in opn
                                             and not is_cleared(e.get("fixed_by"), o)])]
    return []


def default_kb():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "KNOWLEDGE.md")


def default_patterns():
    """The method's patterns that name no target, next to the analysis's KNOWLEDGE.md."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "PATTERNS.md")


def candidate_fnames(items):
    """(entry id, scope) -> candidate file name. Base name `<component>--<method>--<sig><scope>.md`; only names
    shared by several entries (same method and signature in sibling test classes, e.g. the Php/Xml/Yaml
    FrameworkExtensionTest variants) get the test class, then a hash of the entry id if still shared.
    Also returns the (entry id, scope) pairs whose name was shared (their annotate hint needs the class)."""
    import hashlib

    def clean(x):
        x = re.sub(r"[^\w.\-]+", "-", x)
        if len(x) > 150:  # file name limit (255 bytes): long test names keep a prefix + a hash of the whole name
            x = x[:120] + "-" + hashlib.sha1(x.encode()).hexdigest()[:8]
        return x + ".md"
    base = {(eid, scope): clean(f"{short_component(e)}--{meth}--{e['sig']}{scope}") for eid, e, scope, occ, meth in items}
    count = {}
    for n in base.values():
        count[n] = count.get(n, 0) + 1
    out, shared = {}, set()
    for eid, e, scope, occ, meth in items:
        n = base[(eid, scope)]
        if count[n] > 1:
            shared.add((eid, scope))
        if count[n] > 1 and "::" in e["key"]:
            cls = e["key"].split("::")[0].split("\\")[-1]
            n = clean(f"{short_component(e)}--{cls}--{meth}--{e['sig']}{scope}")
        out[(eid, scope)] = n
    count = {}
    for n in out.values():
        count[n] = count.get(n, 0) + 1
    for k, n in out.items():
        if count[n] > 1:
            out[k] = n[:-3] + "--" + hashlib.sha1(k[0].encode()).hexdigest()[:6] + ".md"
    return out, shared


def single_branch_noise(items, passed, min_branches, maintained=None):
    """(entry id, scope) pairs not written as candidates (scan.json candidate_min_branches; 0 = off): the test class
    + signature group (the entry alone for a key without `::`) failed on fewer than `min_branches` distinct branches
    (for PR runs, `<owner>:<head branch>`), never on a maintained branch (`maintained`, a compiled regex), and never
    in a run that passed on re-run (`passed`: passed_ids), and the entry is not annotated (status new, no owner, board, notes or override).
    These are the bugs of the feature / PR branch."""
    if not min_branches:
        return set()
    def group(eid, e):
        return (e["key"].split("::")[0], e["sig"]) if "::" in e["key"] else (eid,)
    branches, rerun = {}, set()
    for eid, e, scope, occ, meth in items:
        g = group(eid, e)
        branches.setdefault(g, set()).update(o["branch"] for o in occ)
        if any(passed_on_rerun(o, passed) or maintained and maintained.search(o["branch"] or "") for o in occ):
            rerun.add(g)  # a re-run pass or a maintained branch keeps the group
    return {(eid, scope) for eid, e, scope, occ, meth in items
            if len(branches[group(eid, e)]) < min_branches and group(eid, e) not in rerun
            and e.get("status", "new") == "new"
            and not any(e.get(k) for k in ("owner", "board", "notes", "classification_override"))}


def candidate_items(args, backlog, scan):
    """(items, noise, min_branches): the (entry id, entry, scope, occurrences, method) tuples of the entries that have a
    candidate scope (candidate_scopes), and the (entry id, scope) pairs of them that get no candidate file
    (single_branch_noise, scan.json candidate_min_branches). Used by `candidates`, and by `link` to skip the noise."""
    skip = tuple(scan.get("out_of_scope_branches", []))
    items = []
    for eid in sorted(backlog):
        e = backlog[eid]
        for scope, occ in candidate_scopes(e, skip, watch_cutoff(scan)):
            meth = (e["key"].split("::", 1)[1] if "::" in e["key"]
                    else re.sub(r"\W+", "-", e["key"].split(" › ", 1)[1]).strip("-")[-90:].strip("-") if " › " in e["key"]
                    else re.sub(r"\W+", "-", e["key"]).strip("-"))
            items.append((eid, e, scope, occ, meth))
    min_br = int(scan.get("candidate_min_branches") or 0)
    maintained = re.compile(CFG.get("maintained_branches_regex") or (
        "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$" if scan.get("maintained_branches")
        else DEFAULT_MAINTAINED))
    noise = single_branch_noise(items, passed_ids(load_ledger(args), load_allruns(args)),
                                min_br, maintained)
    return items, noise, min_br


def effective_board(e, causes):
    """The board record of an entry: its cause's (causes.json `board`) when the cause has one, else its own `board`."""
    return (causes.get(e.get("cause") or "") or {}).get("board") or e.get("board") or ""


# The [group, subgroup] pairs board_group returns; the site's page lists each, SITE_SPLITS applied (selftest board_groups).
BOARD_GROUPS = (("regressed", "again"), ("regressed", "open"), ("board", ""), ("analyzed", ""), ("ci", ""),
                ("triaged", "inconclusive"), ("todo", "flakysig"), ("todo", "unknown"), ("todo", "ci"),
                ("todo", "nocause"), ("others", "realsig"), ("others", "ruled"), ("others", "expired"),
                ("others", "fixed"), ("others", "unattributed"))
# Pairs the site shows in parts, which `pages` tells apart (site_place) once the state directories are merged.
FIX_FOLDS = ("wip", "draft", "open", "merged", "closed")
SITE_SPLITS = {("board", ""): FIX_FOLDS, ("others", "fixed"): ("fixed-here", "fixed-elsewhere")}
SITE_ONLY = {("others", "open-elsewhere"), ("branch", "")}  # pairs no entry has (site_place, lead_cards)
# Board stage -> the state fix-states.json holds: all the public repository and site know of a stage. An `open` one is `draft`
# when the record says so (fix_state).
STAGE_STATES = {
    **dict.fromkeys(("investigating", "fix-proposed", "in-review", "rework", "green"), "wip"),
    **dict.fromkeys(("created", "ci-failed", "waiting-for-review", "commented", "commented-action", "requested-change"), "open"),
    "maintainer-hold": "draft", "on-hold": "hold",
    "merged": "merged", "rejected": "closed", "already-fixed": "already-fixed", "already-open": "already-open",
    "dropped": "dropped"}


def board_group(e, causes=None, skip=(), cutoff=""):
    """[group, subgroup] of a backlog entry on the Candidates site, by its next action. First match wins. A
    cause slug that `causes` does not hold counts as no cause. `skip` and `cutoff` as for candidate_scopes, whose
    rule decides the fixed entries a fix does not reach and the expired watches."""
    causes = causes or {}
    status = e.get("status") or "new"
    cls = e.get("classification_override") or e["classification"]
    if status == "regressed":
        return ["regressed", "again"]
    if status == "fixed":
        return ["regressed", "open"] if candidate_scopes(e, skip, cutoff) else ["others", "fixed"]
    if is_ci(e) and e.get("cause") in causes:
        return ["ci", ""]
    held = effective_board(e, causes)
    if (held or e.get("cause") in causes) and status in ("not-flaky", "wontfix"):  # ruled: no longer on its card
        return ["others", "ruled"]
    if held:
        return ["board", ""]
    if e.get("cause") in causes:
        return ["analyzed", ""]
    if is_ci(e):
        return ["others", "ruled"] if status in ("not-flaky", "wontfix") else ["todo", "ci"]
    if e["kind"] == "unattributed":
        return ["others", "unattributed"]
    if status == "new":
        return ["others", "realsig"] if cls == "real" else ["todo", "flakysig" if cls in TEST_CLASSES else "unknown"]
    if status in ("not-flaky", "wontfix") or cls == "real":
        return ["others", "ruled"]
    if cls in TEST_CLASSES:  # a verdict with no cause: annotate refuses one since 2026-12-10, older ones remain
        return ["todo", "nocause"]
    return ["others", "expired"] if watch_expired(e, in_scope(e, skip), cutoff) else ["triaged", "inconclusive"]


FIXER_PROMPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixer-prompt.md")


def fixer_template():
    """(template, type notes) of fixer-prompt.md for card_prompt. The file's parts, split by `---` lines: what it
    documents, the template, the sentence {type_note} takes on a state-leak card, what {pick} takes in a prompt
    with no board record and in one whose record and claim are made (`next --prompt --board`), then the template of a
    red branch's card, `branch` in the notes."""
    with open(FIXER_PROMPT, encoding="utf-8") as f:
        _, template, leak_note, pick, picked, branch = f.read().split("\n---\n", 5)
    return template, {"state-leak": " ".join(leak_note.split()), "pick": pick.strip(), "picked": picked.strip(), "branch": branch}


def card_prompt(card, repo, state_dir, template, type_notes, board=""):
    """The fixer's start prompt for a cause card; `board`: the record that already claims it."""
    notes = type_notes or {}
    vals = {"slug": card["id"], "title": card["title"], "mechanism": card["mechanism"], "fix_idea": card["fix_idea"] or "—",
            "evidence": "\n".join(f"- {x}" for x in card["evidence"]) or "- —",
            "members": "\n".join(f"- `{i}`" for i in card["members"]), "entries": str(card["entries"]),
            "failures": str(card["failures"]), "ticket": card["ticket"] or "none", "repo": repo or "", "dir": state_dir,
            "confidence": f", {CONFIDENCE[card['confidence']]}" if card.get("confidence") in CONFIDENCE else "",
            "type_note": (" " + notes[card["type"]]) if notes.get(card["type"]) else "", "board": board}
    if card["type"] == "branch":
        x, template = card["lead"], notes.get("branch", template)
        vals.update({k: str(x[k]) for k in ("workflow", "branch", "since", "last_run", "runs", "brief")}, lead=x["id"], type_note="",
                    green=f"{x['last_green']['date']}, run {x['last_green']['run']}" if x["last_green"] else "none in the scan")

    def fill(text):
        return re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), m.group(0)), text)
    vals["pick"] = fill(notes.get("picked" if board else "pick", ""))
    return fill(template).strip() + "\n"


CI_FIRST = ("torule", "repeat")  # CI card states shown first: a verdict to give, a "no" that failed again


def ci_state(card):
    """State of a CI environment card from its cause's verdict: `torule` (none), `fix` (yes), `repeat` (no, and a
    member failed on a UTC day strictly after `actionable_on`), `parked` (no, no failure since)."""
    v = card.get("actionable") or ""
    if v == "yes":
        return "fix"
    if v == "no":
        return "repeat" if (card.get("last_seen") or "")[:10] > (card.get("actionable_on") or "") else "parked"
    return "torule"


def sort_cards(cards):
    """Failures, then last failure; CI cards to rule or failing again after a "no" before the other CI cards."""
    cards.sort(key=lambda g: g.get("last_seen") or "", reverse=True)
    cards.sort(key=lambda g: -int(g.get("failures") or 0))
    cards.sort(key=lambda g: (g.get("group") or [""])[0] == "ci" and (g["group"] + [""])[1] not in CI_FIRST)


def cause_groups(records, causes, template, type_notes=None, state_dir=""):
    """The cards of the Candidates site (groups.json) from the records of candidates.json and others.json: one per
    board record (id: the cause slug that holds it, else the record id), one per cause with no board record, and one
    per CI cause (group `ci`, its board record shown on it). Only records of the `board`, `analyzed` and `ci` groups
    are members, so a card whose members are all fixed is not written. `type`: `ci`, `state-leak` (a member of class
    state-leak) or `flaky`. `ticket`: the cause's (the analysis's pre-fix gate; a page may hold the fixer prompt back
    until it is set). A CI card carries the cause's ACTIONABLE_FIELDS and its state (ci_state) as subgroup.
    `prompt` (test cards with no board record): card_prompt, `template` with {slug}, {title}, {mechanism}, {confidence}, {fix_idea},
    {evidence}, {members}, {entries}, {failures}, {ticket}, {repo}, {dir}, {pick}, and {type_note}: `type_notes[type]`
    after a space, empty for a type with none."""
    held = {c["board"]: s for s, c in causes.items() if c.get("board")}
    cards = {}
    for r in records:
        if r["group"][0] == "ci":
            cards.setdefault(r["cause"], []).append(r)
        elif r["group"][0] in ("board", "analyzed"):
            cards.setdefault(held.get(r["board"], r["board"]) if r["board"] else r["cause"], []).append(r)
    out = []
    for gid in sorted(cards):
        members, c = cards[gid], causes.get(gid) or {}
        ids = sorted(f"{r['test']}#{r['sig']}" for r in members)
        ci = any(r["group"][0] == "ci" for r in members)
        typ = "ci" if ci else "state-leak" if any(r.get("class") == "state-leak" for r in members) else "flaky"
        g = {"id": gid, "board": members[0]["board"], "group": ["board" if members[0]["board"] else "analyzed", ""],
             "type": typ,
             "title": c.get("title", ""), "mechanism": c.get("mechanism", ""), "confidence": c.get("confidence", ""), "evidence": c.get("evidence", []),
             "fix_idea": c.get("fix_idea", ""), "ticket": c.get("ticket", ""), "members": ids, "entries": len(ids),
             "failures": sum(r["occurrences"] for r in members), "last_seen": max(r["last_seen"] for r in members),
             "branches": sorted({b for r in members for b in r["branches"]}, key=lambda b: (branch_version(b), b))}
        if ci:
            g.update({f: c.get(f, "") for f in ACTIONABLE_FIELDS})
            g["group"] = ["ci", ci_state(g)]
        g["prompt"] = "" if ci or g["board"] or not c else card_prompt(g, REPO, state_dir, template, type_notes)
        out.append(g)
    sort_cards(out)
    return out


def lead_file(a):
    """The name of a red branch's brief in out/candidates/."""
    return f"branch--{re.sub(r'[^A-Za-z0-9.]+', '-', a['sig']).strip('-')}.md"


def lead_cards(leads, causes, template, type_notes, state_dir, taken=()):
    """The cards of the red branches, one per cause with a `lead`: type `branch`, group `branch`, or `board` once a record holds
    the cause. No entry belongs to such a cause: the card shows the lead's own, and `failures` counts its red runs. `leads`: slug ->
    its lead (lead_of_cause). Green again and no record: no card. `taken`: ids of cards that exist, which stay."""
    out = []
    for slug, a in sorted(leads.items()):
        c = causes[slug]
        if slug in taken or not (c.get("board") or a["red"]):
            continue
        g = {"id": slug, "board": c.get("board") or "", "group": ["board" if c.get("board") else "branch", ""], "type": "branch", "repo": REPO,
             **{f: c.get(f, "") for f in ("title", "mechanism", "confidence", "fix_idea", "ticket")}, "evidence": c.get("evidence") or [],
             "members": a["entries"], "entries": len(a["entries"]), "failures": len(a["runs"]), "last_seen": a["last_seen"], "branches": a["branches"],
             "lead": {"id": a["sig"], "workflow": a["workflow"], "branch": a["branches"][0], "since": a["first_seen"], "last_run": a["last_run"],
                      "last_green": a["last_green"], "runs": len(a["runs"]), "red": a["red"], "brief": f"{state_dir}/out/candidates/{lead_file(a)}"}}
        g["prompt"] = "" if g["board"] else card_prompt(g, REPO, state_dir, template, type_notes)
        out.append(g)
    return out


def lead_of_cause(backlog, series, name, live=()):
    """The lead a cause's `lead` names: one of `live` (red_leads), else as it was at its last red run, which holds what joined
    it on the way; None when the scan no longer has the run."""
    a = next((a for a in live if lead_named(a, name)), None)
    if a:
        return a
    m = LEAD_ID.fullmatch(name or "")
    for k, (rows, _) in series.items() if m else ():
        if f"{k[0]}@{k[1]}" == m[1]:
            i = next((i for i, x in enumerate(rows) if x[1] == int(m[2])), None)
            a = None if i is None else red_lead(backlog, series, k, i)
            last = a and red_lead(backlog, series, k, next(i for i, x in enumerate(rows) if x[1] == a["runs"][-1]))
            return last if last and lead_named(last, name) else a
    return None


def lead_brief(a, backlog, cause, slug):
    """The text of a red branch's brief, for the triage, the fixer and the reviewer."""
    def run(rid, day=""):
        o = next((o for eid in a["entries"] for o in backlog[eid]["occurrences"] if o["run_id"] == rid), {})
        return f"[{rid}]({run_url(rid, o.get('project'))})" + (f", {day}" if day else "")
    jobs = {}
    for eid in a["entries"]:
        for o in backlog[eid]["occurrences"]:
            if o["run_id"] in a["runs"] and o["branch"] == a["branches"][0]:
                jobs.setdefault((o["run_id"], o["job_id"]), (o, []))[1].append(eid)
    lines = [f"# {a['branches'][0]} stays red: {md(a['message'][:100])}", "",
             "<!-- generated by flaky_scan.py candidates; do not edit -->", "", "| field | value |", "|---|---|",
             f"| lead | `{md(a['sig'])}` |", f"| workflow, branch | {md(a['workflow'])}, {md(a['branches'][0])} |",
             f"| cause | {f'`{slug}`: ' + md(cause['title']) if slug else '— (to triage: flaky-scan/README.md, Branches that stay red)'} |",
             *([f"| mechanism (from the triage) | {md(cause.get('mechanism') or '—')} |",
                f"| how it is known | {CONFIDENCE.get(cause.get('confidence'), 'not said')} |"] if slug else []),
             f"| board record | {md((cause or {}).get('board')) or '— (not picked)'} |",
             f"| last green run | {run(a['last_green']['run'], a['last_green']['date']) if a['last_green'] else 'none in the scan'} |",
             f"| first red run | {run(a['runs'][0], a['first_seen'])} |", f"| last red run | {run(a['runs'][-1], a['last_seen'])} |",
             f"| still red at the last run scanned ({a['last_run']}) | {'yes' if a['red'] else 'no'} |", "", "## Messages", "",
             *(f"- `{md(x)}`" for x in a["messages"]), "", f"## Entries ({len(a['entries'])})", "",
             "Entries that began on different days may be two breakages: the cause above is then one of them.", "",
             *(f"- {a['spans'][x][0]} to {a['spans'][x][1]}: `{md(x)}`: {md(backlog[x]['occurrences'][-1]['excerpt'][:120])}" for x in a["entries"])]
    if a["also"]:
        lines += ["", f"Failed in the same run, not for as long ({len(a['also'])}): " + ", ".join(f"`{md(x)}`" for x in a["also"][:20])]
    lines += ["", "## Failed jobs", "", "| run | job | job name | sha | date | entries |", "|---|---|---|---|---|---|"]
    lines += [f"| [{r}]({run_url(r, o.get('project'))}) | [{j}]({job_url(r, j, o.get('project'))}) | {md(o['job'])} | {o['sha']} | {o['date']} | {len(ids)} |"
              for (r, j), (o, ids) in sorted(jobs.items())]
    return "\n".join(lines + ["", "How such a failure is fixed and reviewed: FIXER.md, \"Fails every time\"."]) + "\n"


def cmd_candidates(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    broken = jload(outp(args, "broken_runs.json"), {}) or {}
    causes = load_causes(args)
    lost = sorted(eid for eid, e in backlog.items() if e.get("cause") and e["cause"] not in causes)
    if lost:
        print(f"warning: {len(lost)} entries name a cause missing from causes.json (shown without it): "
              f"{', '.join(lost[:5])}", file=sys.stderr)
    kb_path = os.path.abspath(args.kb or default_kb())
    kb = pattern_rows(kb_path)
    notes = repro_notes(os.path.join(os.path.dirname(kb_path), "repro"))
    scan = jload(p(args, "scan.json"), {}) or {}
    skip, cutoff = tuple(scan.get("out_of_scope_branches", [])), watch_cutoff(scan)
    outdir = outp(args, "candidates")
    os.makedirs(outdir, exist_ok=True)
    written, index = set(), []
    items, noise, min_br = candidate_items(args, backlog, scan)
    items = [x for x in items if (x[0], x[2]) not in noise]
    fnames, shared = candidate_fnames(items)
    for eid, e, scope, occ, meth in with_progress("candidates: files", items):
        fname = fnames[(eid, scope)]
        written.add(fname)
        cls = e.get("classification_override") or e["classification"]
        fb = e.get("fixed_by") or {}
        branches = sorted({o["branch"] for o in occ}, key=lambda b: (branch_version(b), b))
        text = " ".join([e["key"]] + [o["excerpt"] for o in occ])
        kb_hits = [(path, r) for path, r in kb if any(f_ in text for f_ in r[3])]
        windows_only = all("windows" in o["workflow"] for o in occ)
        tp = test_file(e)
        lines = [
            f"# {e['key']}", "",
            "<!-- generated by flaky_scan.py candidates; do not edit: set manual fields with `annotate` (manual.json) -->", "",
            "| field | value |", "|---|---|",
            f"| test | `{md(e['key'])}` |",
            f"| signature | `{e['sig']}` (entry id `{md(eid)}`) |",
            f"| class | {cls} ({md(e['reason'])}) |"] + [
            f"| suggested verdict | real, rule {s['rule']}: {md(s['evidence'])}. Confirm: `flaky_scan.py annotate "
            f"--accept-suggested {s['rule']} --owner <you> --match '^{re.escape(eid)}$'` |" for s in e.get("suggested") or []] + [
            f"| status | {e.get('status', 'new')}{' (scope: branches ' + ', '.join(branches) + ' not reached by the fix)' if scope else ''} |",
            f"| owner | {md(e.get('owner')) or '—'} |",
            f"| board record | {md(effective_board(e, causes)) or '— (not picked)'} |",
            f"| cause | {('`' + e['cause'] + '`: ' + md(causes[e['cause']]['title'])) if e.get('cause') in causes else '—'} |",
            f"| branches | {', '.join(branches)} |",
            f"| first / last seen | {min(o['date'] for o in occ)} / {max(o['date'] for o in occ)} |", "",
            "## Occurrences", "",
            "| run | job | branch | job name | sha | date | excerpt |", "|---|---|---|---|---|---|---|"]
        for o in sorted(occ, key=lambda o: (o["date"], o["run_id"], o["job_id"])):
            lines.append(f"| [{o['run_id']}]({run_url(o['run_id'], o.get('project'))}) "
                         f"| [{o['job_id']}]({job_url(o['run_id'], o['job_id'], o.get('project'))}) "
                         f"| {o['branch']} | {md(o['job'])} | {o['sha']} | {o['date']} | {md(o['excerpt'][:160])} |")
        lines += ["", "## Notes, links and fix status", ""]
        lines.append(f"- Notes: {md(e.get('notes')) or '—'}")
        lines.append("- Related issues/PRs (full-text search, may be noise): " +
                     (", ".join(f"#{l['number']}{' (PR)' if l['pr'] else ''} {md(l['title'][:60])}" for l in e.get("links", [])) or "—"))
        if fb.get("pr"):
            lines.append(f"- Fixed by #{fb['pr']} (merged {fb.get('merged_at', '?')}; commits "
                         f"{', '.join(f'{b}={c}' for b, c in sorted((fb.get('commits') or {}).items()))}).")
        chk = e.get("fix_check") or {}
        if chk.get("open_branches"):
            lines.append(f"- The fix does not reach: {', '.join(chk['open_branches'])} (lower than every fix commit).")
        for b, x in sorted((fb.get("cleared") or {}).items()):
            lines.append(f"- Failures on {b} up to {x['until']} do not count: {md(x['why'])}")
        if chk.get("regressed_runs"):
            lines.append(f"- REGRESSED after the fix in runs {', '.join(map(str, chk['regressed_runs']))}"
                         + ("." if fb.get("commits") else " (pushes on the base branch after the merge date: no fix "
                            "commit is recorded, so no commit was checked; `annotate --fix-commit` to check them)."))
        if not fb.get("pr"):
            lines.append("- No upstream fix recorded.")
        lines.append("- Pattern rows (PATTERNS.md, KNOWLEDGE.md key Patterns): " + (
            "; ".join(f"[{pattern_label(path, kb_path)} line {r[4]}]({os.path.relpath(path, outdir).replace(os.sep, '/')}) "
                      f"(`{md(r[3][0][:60]) if r[3] else '?'}`)" for path, r in kb_hits)
            if kb_hits else "none matched"))
        cls_short = e["key"].split("::")[0].split("\\")[-1] if "::" in e["key"] else None
        held_by = effective_board(e, causes)
        note_hits = [n_ for n_, text_ in notes if (cls_short and f"{cls_short}::{meth}" in text_)
                     or note_named(text_.split("\n", 1)[0], held_by)]
        lines.append("- Investigation notes: " + (", ".join(
            f"[{n_}]({os.path.relpath(os.path.join(os.path.dirname(kb_path), n_), outdir).replace(os.sep, '/')})"
            for n_ in note_hits) if note_hits else "none (write one from `repro/TEMPLATE.md` when you investigate)"))
        lines += ["", "## Worker brief", "",
                  (f"- Base branch: **{scan['base_branch']}** (scan.json `base_branch`; the repository's checklist decides, "
                   "FIXER.md step 3)." if scan.get("base_branch") else
                   f"- Base branch to try: **{branches[0]}** (lowest branch with an occurrence); first check lower maintained "
                   f"branches with `git show upstream/<branch>:{tp or '<test file>'}` (FIXER.md step 3)."),
                  f"- Test: `{tp}`" if tp else f"- Signature `{md(e['key'])}` is not a single test: find the failing test in the run logs first.",
                  "- Duplicates first, before any investigation: someone else's pull request, open, draft, merged or closed, and issues, by method "
                  "name (FIXER.md step 2 and FIXER-CASES.md, \"Someone else's pull request\"). An open one that is not a draft stops the work.",
                  "- Intent first: write what the test must catch before the mechanism (FIXER.md, step 0b).",
                  "- Repro: " + ("Windows only: KNOWLEDGE.md key Windows repro (fork Actions). " if windows_only else "")
                  + "Inject the delay, clock shift or leftover state at the suspected point rather than looping "
                  "(PATTERNS.md section 2).",
                  "- Done when: the reviewer answered GREEN and the session pushed the fix branch, or the entry is rejected; `flaky_scan.py annotate "
                  f"'{(re.escape(e['key'].split('::')[0].split(chr(92))[-1] + '::') if (eid, scope) in shared else '') + meth + '#' + e['sig'] if '::' in e['key'] else re.escape(eid)}' --status fix-proposed|wontfix --owner <you> --append-notes ... [--board <id>]` is committed (`manual.json`), "
                  "and the board record is updated."]
        with open(os.path.join(outdir, fname), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        index.append((fname, e, cls, branches, occ))
    series = red_series(backlog, load_ledger(args), load_allruns(args), re.compile(CFG.get("maintained_branches_regex") or DEFAULT_MAINTAINED), skip)
    live = red_leads(backlog, series, scan.get("until") or "")
    leads = {s: a for s, a in ((s, lead_of_cause(backlog, series, c.get("lead"), live)) for s, c in causes.items() if c.get("lead")) if a}
    for a in [*leads.values(), *live]:
        if lead_file(a) not in written:
            slug = next((s for s in [*lead_causes(args), *leads] if s in leads and (leads[s] is a or lead_named(a, causes[s]["lead"]))), "")
            written.add(lead_file(a))
            with open(os.path.join(outdir, lead_file(a)), "w", encoding="utf-8") as f:
                f.write(lead_brief(a, backlog, causes.get(slug), slug))
    for old in sorted(glob.glob(os.path.join(outdir, "*.md"))):
        if os.path.basename(old) not in written and os.path.basename(old) != "README.md":
            os.remove(old)
    out = ["# Flaky candidates", "",
           "Generated by `flaky_scan.py candidates` (part of `all`): one file per open flaky/unknown entry "
           "(status new, triaged, fix-proposed or regressed, or a branch a fix does not reach; no kind fatal, unattributed, "
           "infra, setup or notice). Do not edit; use `annotate`. "
           + (f"A watch (status triaged, class unknown, no board record) with no failure since {cutoff} "
              f"({WATCH_DAYS} days before scan.json `until`) is not listed. " if cutoff else "") +
           "The fixer gate counts failures summed over a cause group (groups.json); a row with 1 failure and no cause passes it "
           "only with a pattern row (PATTERNS.md, KNOWLEDGE.md key Patterns) or a sibling fix "
           "(FIXER.md, gate)."
           + (f" Out-of-scope branches (scan.json): {', '.join(skip)}." if skip else "")
           + (f" Not listed, no file: {len(noise)} entries whose test class + signature failed on fewer than {min_br} "
              "branches and never in a run that passed on re-run (scan.json `candidate_min_branches`; on PR runs, "
              "the PR's own bugs). See ../BACKLOG.md for them." if noise else "")
           + (f" Left out of the backlog: {len(broken['runs'])} runs broken as a whole, more than {broken['limit']} "
              "distinct entries failed in each, on a branch that is not maintained (scan.json `broken_run_max_entries`); "
              f"{broken['entries_left_out']} entries failed only there. See ../broken_runs.json for the runs."
              if broken.get("runs") else ""), "",
           "| file | test | sig | class | status | branches | occ | last seen | board |", "|---|---|---|---|---|---|---|---|---|"]
    def row(fname, e, cls, branches, occ):
        return (f"| [{fname}]({fname}) | `{md(e['key'].split(chr(92))[-1])}` | {e['sig']} | {cls} | {e.get('status', 'new')} "
                f"| {', '.join(branches)} | {len(occ)} | {max(o['date'] for o in occ)} | {md(effective_board(e, causes)) or '—'} |")
    out += [row(*x) for x in sorted(index, key=lambda x: (-len(x[4]), x[0]))]
    with open(os.path.join(outdir, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    # Data for the Candidates site: one record per line.
    recs = [{"repo": REPO, "file": fname, "test": e["key"], "sig": e["sig"], "class": cls, "status": e.get("status", "new"),
             "group": board_group(e, causes, skip, cutoff), "board": effective_board(e, causes),
             "cause": e["cause"] if e.get("cause") in causes else "", "branches": branches, "occurrences": len(occ),
             "inherited": e.get("inherited_from") or "",
             **({"suggested": e["suggested"]} if e.get("suggested") else {}),
             "last_seen": max(o["date"] for o in occ),
             "jobs": [{"url": job_url(o["run_id"], o["job_id"], o.get("project")), "branch": o["branch"], "date": o["date"],
                       "job": o["job"], "excerpt": o["excerpt"][:160]}
                      for o in sorted(occ, key=lambda o: (o["date"], o["run_id"], o["job_id"]), reverse=True)]}
            for fname, e, cls, branches, occ in sorted(index, key=lambda x: (-len(x[4]), x[0]))]
    write_records(os.path.join(outdir, "candidates.json"), recs)
    # The rest of the backlog for the board's other groups (not fixer targets, no brief file): the 3 latest jobs only.
    listed = {x[0] for x in items}
    others = []
    for eid in sorted(backlog):
        e = backlog[eid]
        occ = sorted(e["occurrences"], key=lambda o: (o["date"], o["run_id"], o["job_id"]), reverse=True)
        if eid in listed or not occ:
            continue
        others.append({"repo": REPO, "test": e["key"], "sig": e["sig"], "kind": e["kind"],
                       "group": board_group(e, causes, skip, cutoff),
                       "cause": e["cause"] if e.get("cause") in causes else "",
                       "class": e.get("classification_override") or e["classification"], "status": e.get("status", "new"),
                       "board": effective_board(e, causes), "reason": e.get("reason") or "", "notes": (e.get("notes") or "")[:400],
                       "inherited": e.get("inherited_from") or "",
                       **({"suggested": e["suggested"]} if e.get("suggested") else {}),
                       "fixed_pr": (e.get("fixed_by") or {}).get("pr") or 0,
                       **fixed_url(e, scan), **fixed_commit(e),
                       "branches": sorted({o["branch"] for o in occ}, key=lambda b: (branch_version(b), b)),
                       "occurrences": len(occ), "first_seen": occ[-1]["date"], "last_seen": occ[0]["date"],
                       "jobs": [{"url": job_url(o["run_id"], o["job_id"], o.get("project")), "branch": o["branch"], "date": o["date"],
                                 "job": o["job"], "excerpt": o["excerpt"][:160]} for o in occ[:3]]})
    others.sort(key=lambda r: (-r["occurrences"], r["test"], r["sig"]))
    write_records(os.path.join(outdir, "others.json"), others)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state_dir = os.path.relpath(os.path.abspath(args.dir), root).replace(os.sep, "/")
    groups = cause_groups(recs + others, causes, *fixer_template(), state_dir=state_dir)
    groups += lead_cards(leads, causes, *fixer_template(), state_dir, {g["id"] for g in groups})
    sort_cards(groups)
    write_records(os.path.join(outdir, "groups.json"), groups)
    print(f"candidates: {len(index)} files in {outdir}, {len(noise)} not listed (single branch), "
          f"{len(others)} other backlog entries in others.json, {len(groups)} cards in groups.json", file=sys.stderr)


def fixed_url(e, scan):
    """{"fixed_url"} of an entry fixed on GitLab: fixed_by.pr is an issue number there (commit titles name the issue), so
    its address is scan.json `tracker.issue`. {} on GitHub, where the page makes the pull request's address."""
    pr, issue = (e.get("fixed_by") or {}).get("pr"), (scan.get("tracker") or {}).get("issue")
    return {"fixed_url": issue.replace("{number}", str(pr)) if issue else ""} if on_gitlab() and pr else {}


def fixed_commit(e):
    """{"fixed_commit"}: the address of the commit that fixed an entry, on the lowest branch, when no number names what did."""
    fb = e.get("fixed_by") or {}
    commits = fb.get("commits") or {}
    if fb.get("pr") or not commits:
        return {}
    sha = commits[min(commits, key=lambda b: (branch_version(b), b))]
    return {"fixed_commit": f"https://{GITLAB['host']}/{REPO}/-/commit/{sha}" if on_gitlab() else f"https://github.com/{REPO}/commit/{sha}"}


BOARD_FILES = ("candidates.json", "others.json", "groups.json")


def write_records(path, recs):
    with open(path, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in recs) + "\n]\n")


def build_provenance(dirs, here=None):
    """(commit, dirty) of the scanned state dirs: HEAD of the script's repository, and "true" when a tracked or
    untracked file under the dirs differs from it ("unknown" when git cannot tell, e.g. a dir outside the repo)."""
    here = here or os.path.dirname(os.path.abspath(__file__))
    def git(*a):
        r = subprocess.run(["git", "-C", here, *a], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    commit = (git("rev-parse", "HEAD") or "").strip()
    status = git("status", "--porcelain", "--untracked-files=all", "--", *[os.path.abspath(d) for d in dirs])
    return commit, "unknown" if status is None else "true" if status.strip() else "false"


def merge_across_dirs(files, order, sources):
    """One record of the site per repo + test + sig over the state dirs (pr/ and symfony/ both scan symfony/symfony):
    the copies of a signature become one record, kept in the file of its primary copy, with `dirs` (primary first),
    occurrences summed, first/last seen and branches over all copies, and their jobs (the 3 latest in others.json).
    Primary: a copy from a directory another inherits decisions from (`sources`), then one a triage looked at
    (group other than todo), then the first in `order`. When the primary is not fixed, a copy its own directory marks
    fixed stays in `dirs` but its failures, dates, branches and jobs do not count: they predate that fix. Cards (groups.json) of one repo and one board record, or one
    cause slug, become one card over all their members, and every card's failures are its members' merged
    occurrences, so the fixer gate counts every directory. `files`: file name -> rows, each with its `dir`."""
    def rank(r):
        return (0 if r["dir"] in sources else 1, 0 if (r.get("group") or [""])[0] != "todo" else 1, order.index(r["dir"]))
    copies = {}
    for n in ("candidates.json", "others.json"):
        for r in files[n]:
            copies.setdefault((r.get("repo") or "", r["test"], r["sig"]), []).append((n, r))
    out, merged_of = {"candidates.json": [], "others.json": []}, {}
    for n in ("candidates.json", "others.json"):
        for r in files[n]:
            k = (r.get("repo") or "", r["test"], r["sig"])
            pn, prim = min(copies[k], key=lambda x: rank(x[1]))
            if r is not prim:
                continue
            if len(copies[k]) == 1:
                out[n].append(r)
                merged_of[k] = r
                continue
            allc = [prim] + sorted((c for _, c in copies[k] if c is not prim), key=lambda c: order.index(c["dir"]))
            dirs_ = [c["dir"] for c in allc]
            if prim.get("group") != ["others", "fixed"]:
                allc = [c for c in allc if c.get("group") != ["others", "fixed"]]
            m = dict(prim, dirs=dirs_, occurrences=sum(int(c.get("occurrences") or 0) for c in allc),
                     last_seen=max(c.get("last_seen") or "" for c in allc),
                     branches=sorted({b for c in allc for b in c.get("branches") or []}, key=lambda b: (branch_version(b), b)))
            firsts = [c["first_seen"] for c in allc if c.get("first_seen")]
            if firsts:
                m["first_seen"] = min(firsts)
            jobs = sorted((j for c in allc for j in c.get("jobs") or []),
                          key=lambda j: (j.get("date") or "", j.get("url") or ""), reverse=True)
            m["jobs"] = jobs if pn == "candidates.json" else jobs[:3]
            out[pn].append(m)
            merged_of[k] = m
    repo_of = {}
    for rows in out.values():
        for r in rows:
            for d in r.get("dirs") or [r["dir"]]:
                repo_of.setdefault(d, r.get("repo") or "")
    def card_key(c):
        return (c.get("repo") or repo_of.get(c["dir"], c["dir"]), c.get("board") or "cause:" + c["id"].split("/", 1)[-1])
    cards = {}
    for c in files["groups.json"]:
        cards.setdefault(card_key(c), []).append(c)
    groups = []
    for c in files["groups.json"]:
        same = cards[card_key(c)]
        prim = min(same, key=lambda x: (0 if x["dir"] in sources else 1, order.index(x["dir"])))
        if c is not prim:
            continue
        g = dict(c)
        if c.get("type") == "branch" and len(same) == 1:  # its members are the lead's, not its own: nothing to sum
            groups.append(g)
            continue
        members = sorted({x for s_ in same for x in s_.get("members") or []})
        repo = repo_of.get(c["dir"], "")
        found = [merged_of[(repo, *x.rsplit("#", 1))] for x in members if (repo, *x.rsplit("#", 1)) in merged_of]
        uniq = list({id(r): r for r in found}.values())
        g.update(members=members, entries=len(members), last_seen=max(s_.get("last_seen") or "" for s_ in same),
                 branches=sorted({b for s_ in same for b in s_.get("branches") or []}, key=lambda b: (branch_version(b), b)),
                 failures=sum(int(r.get("occurrences") or 0) for r in uniq) if uniq else sum(int(s_.get("failures") or 0) for s_ in same))
        if len(same) > 1:
            g["dirs"] = [prim["dir"]] + sorted((s_["dir"] for s_ in same if s_ is not prim), key=order.index)
        if (g.get("group") or [""])[0] == "ci":
            g["group"] = ["ci", ci_state(g)]  # a member of another dir may have failed after the verdict
        groups.append(g)
    sort_cards(groups)
    return {**out, "groups.json": groups}


BOARD_DROPPED = ("branches", "file", "cause", "kind")  # the site does not read them (branch_count stays)


def board_row(r):
    """A row without the fields no reader uses, `branches` kept as its length `branch_count`."""
    return {**{k: v for k, v in r.items() if k not in BOARD_DROPPED},
            **({"branch_count": len(r["branches"])} if "branches" in r else {})}


def board_merge(dirs):
    """The out/candidates files of the state dirs, merged into one set (merge_across_dirs), and the others/realsig
    records apart, their copies merged among themselves: ({file name: rows}, [real bug records]). Each record and card
    gets `dir`, the directory's name; a card's `id` becomes `<dir>/<id>`."""
    merged, real = {n: [] for n in BOARD_FILES}, []
    for d in dirs:
        name = os.path.basename(os.path.normpath(d))
        src = os.path.join(d, "out", "candidates")
        missing = [n for n in BOARD_FILES if not os.path.isfile(os.path.join(src, n))]
        if missing:
            sys.exit(f"pages: {d} has no out/candidates/{', '.join(missing)}: run "
                     f"`python3 flaky_scan.py --dir {d} all` first")
        for n in BOARD_FILES:
            for r in jload(os.path.join(src, n), []) or []:
                r = dict(r, dir=name)
                if n == "others.json" and r.get("group") == ["others", "realsig"]:
                    real.append(r)
                    continue
                if n == "groups.json":
                    r["id"] = f"{name}/{r['id']}"
                merged[n].append(r)
    names = [os.path.basename(os.path.normpath(d)) for d in dirs]
    sources = {(jload(os.path.join(d, "scan.json"), {}) or {}).get("inherit_decisions_from") or "" for d in dirs} - {""}
    real = merge_across_dirs({"candidates.json": [], "others.json": real, "groups.json": []}, names, sources)["others.json"]
    return merge_across_dirs(merged, names, sources), real


COUNTED = ("realsig", "ruled")  # the sections of Others that the site counts and does not list: nothing to do about them


def counted(recs):
    """What the site says of a section it does not list: {entries, messages, by_repo: [{repo, dirs, messages, entries}]}. One broken
    environment can fail a thousand tests with one message, so messages count too: numbers in them apart, and one of two
    repositories counts once in the total."""
    def said(r):
        return re.sub(r"[0-9]+", "0", next((x for x in (str(j.get("excerpt") or "").strip() for j in r.get("jobs") or []) if x), ""))
    per = {}
    for r in recs:
        x = per.setdefault(r.get("repo") or "", {"dirs": set(), "messages": set(), "entries": 0})
        x["dirs"].update(r.get("dirs") or [r["dir"]])
        x["messages"].add(said(r))
        x["entries"] += 1
    return {"entries": len(recs), "messages": len(set().union(*(x["messages"] for x in per.values()))),
            "by_repo": [{"repo": k, "dirs": sorted(x["dirs"]), "messages": len(x["messages"]), "entries": x["entries"]}
                        for k, x in sorted(per.items())]}


PR_REF = re.compile(r"^[\w.-]+/[\w.-]+#[1-9]\d*$"  # owner/repo#123, or the address of a GitLab merge request
                    r"|^https://[\w-]+(?:\.[\w-]+)+/[\w./-]+/-/merge_requests/[1-9]\d*$")
# What the public site never holds: a claude.ai address (board, artifact, session), a session or scheduled-task id, a token.
PRIVATE_TEXT = re.compile(r"claude\.ai/|\bsession_01[A-Za-z0-9]{20,}|\b(?:cse|trig)_[A-Za-z0-9]{10,}|\blocal_[0-9a-f]{8}-"
                          r"|\bgh[pousr]_[A-Za-z0-9]{36}|\bgithub_pat_[A-Za-z0-9_]{20,}|\bsk-ant-[A-Za-z0-9-]{10,}")
PAGE_FILES = ("index.html", "candidates.js", "style.css", "icon.svg")  # board/pages/, copied with the marks replaced
BUILD_MARK = "__BUILD__"  # by the commit
ICON_MARKS = {"light": "__ICON_LIGHT__", "dark": "__ICON_DARK__"}  # by the tab icon's colours, on a light and a dark tab
ICON_DEFAULT = {"light": "#4a4f5a", "dark": "#d5d8de"}  # neutral grey


def private_texts(x, where=""):
    """(place, text found) for each string of a JSON value, or of a text, that PRIVATE_TEXT matches. The strings are read
    decoded: in the JSON text, a line break is the two characters \\n, and that n would hide an id right after it."""
    if isinstance(x, str):
        return [(where, m.group(0)) for m in PRIVATE_TEXT.finditer(x)]
    items = x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, (list, tuple)) else ()
    return [hit for k, v in items for hit in private_texts(v, f"{where}/{k}") + (private_texts(k, where) if isinstance(k, str) else [])]


def pull_requests(path):
    """pull-requests.json, {board id: "owner/repo#123" or a GitLab merge request's address}: the pull request opened for a
    board record. No file: none."""
    prs = jload(path, {}) or {}
    bad = sorted(k for k, v in prs.items() if not BOARD_ID.match(k) or not isinstance(v, str) or not PR_REF.match(v))
    if bad:
        sys.exit(f"{path}: not a board id with an \"owner/repo#123\" pull request or a merge request address: {', '.join(bad)}")
    return prs


def icon_colors(path):
    """site.json, {"icon": {"light": "#rrggbb", "dark": "#rrggbb"}}: the colours of the site's tab icon. No file:
    ICON_DEFAULT."""
    x = jload(path, {"icon": ICON_DEFAULT})
    icon = x["icon"] if isinstance(x, dict) and set(x) == {"icon"} else None
    if not isinstance(icon, dict) or set(icon) != set(ICON_MARKS) or not all(
            isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) for v in icon.values()):
        sys.exit(f'{path}: not {{"icon": {{"light": "#rrggbb", "dark": "#rrggbb"}}}}')
    return icon


def fix_states(path):
    """fix-states.json, {"read_on": day, "states": {board id: a STAGE_STATES value}}: the board's stages, coarse, as the last
    `fix-states` read them; "theirs", {board id: a PR_REF}: someone else's open pull request. No file: none."""
    x = jload(path, {}) or {}
    states, theirs = x.get("states") or {}, x.get("theirs") or {}
    bad = sorted(k for k, v in states.items() if not BOARD_ID.match(k) or v not in STAGE_STATES.values())
    bad += sorted(k for k, v in theirs.items() if not BOARD_ID.match(k) or not isinstance(v, str) or not PR_REF.match(v))
    if bad or states and not re.fullmatch(r"\d{4}-\d\d-\d\d", str(x.get("read_on"))):
        sys.exit(f"{path}: not {{read_on: day, states: {{board id: state}}, theirs: {{board id: pull request}}}}: {', '.join(bad) or 'read_on'}")
    return {"read_on": x.get("read_on") or "", "states": states, "theirs": theirs}


def fixed_by_ours(r, prs):
    """The board record whose pull request fixed this entry; "" when someone else's change did; None when not known: nothing
    recorded, or a GitLab project, where the number is an issue's. A commit with no number is someone else's: `close` always
    records the number of ours. Two records of one pull request: the entry's own, else the first."""
    if "fixed_url" in r or not r.get("fixed_pr"):
        return "" if str(r.get("fixed_commit")).startswith("https://github.com/") else None
    ref = f"{r.get('repo')}#{r['fixed_pr']}".lower()
    ids = sorted(i for i, x in prs.items() if x.lower() == ref)
    return r["board"] if r.get("board") in ids else ids[0] if ids else ""


def site_place(r, prs, states):
    """(group, record, fields to add) of a merged row on the site; the group ["board", ""]: a member of the record's card. An
    entry follows the change that fixed it, whatever became of its own record; one still open follows its record's pull
    request, and a record with none that is not being worked on leaves its entries where they would be without it."""
    group, board, status = r["group"], r.get("board") or "", r.get("status")
    state = states.get(board, "")
    if group in (["others", "fixed"], ["others", "ruled"]):
        ours = fixed_by_ours(r, prs)
        if group[1] == "ruled" and (status != "wontfix" or ours is None):
            return group, board, {}
        if ours is None and state == "merged":
            ours = board
        return (["board", ""], ours, {"done": True}) if ours else (["others", "fixed-elsewhere"], board, {})
    if group != ["board", ""]:
        return group, board, {}
    if state == "already-open":
        return ["others", "open-elsewhere"], board, {}
    if board not in prs:
        if state == "hold":
            return ["triaged", "inconclusive"], board, {"hold": True}
        if state in ("closed", "dropped", "already-fixed"):
            return ["analyzed", ""], board, {"ended": "close" if state == "already-fixed" else "release"}
    return group, board, {}


def fix_fold(board, rows, prs, states):
    """The FIX_FOLDS fold of a board record's card, the status of its pull request. The snapshot of the board can lag: an entry
    `done` was fixed by this pull request, so it is merged; a record that `states` does not hold, or holds from before its pull
    request, has an open one once `prs` names it."""
    state = states.get(board, "")
    if state == "merged" or any(r.get("done") for r in rows):
        return "merged"
    if state in ("closed", "dropped", "already-fixed"):
        return "closed"
    return state if state == "draft" else "open" if board in prs or state == "open" else "wip"


def site_lead_card(g, prs, states, theirs):
    """The card of a red branch that a record holds, where the site shows it, or None: with the other fixes while it has a pull
    request or is being written, and for good once merged; else among the red branches, saying why, as long as the branch is red."""
    board, red = g["board"], g["lead"]["red"]
    state = states.get(board, "")
    if state != "already-open" and (board in prs or state not in ("hold", "closed", "dropped", "already-fixed")):
        return dict(g, group=["board", fix_fold(board, [], prs, states)])
    more = ({"other_pr": theirs[board]} if theirs.get(board) else {}) if state == "already-open" else {"hold": True} if state == "hold" else {
        "ended": "close" if state == "already-fixed" else "release"}
    return dict(g, group=["branch", ""], state=state, **more) if red else None


def site_fix_cards(merged, causes, prs, states, theirs=None):
    """`merged` (board_merge) as the site shows it: each row where site_place puts it, and one card per repository and board
    record, over all the entries its pull request fixed or is to fix, where the backlog's cards (cause_groups) stop at the open
    ones. For the site only: the choice of the next cause, the gate and the failure counts read `merged` as it is. Every row in
    a card group is a member of one card, whose `dirs` hold the row's, since the page finds a member by its directory.
    `open_tests`: the members not done. A record with a CI card has no other: what it fixed is in others/fixed-here. `causes`:
    directory -> its causes.json; the card's texts are those of the cause that holds the record, else of the one cause its
    entries name. A red branch's card has no row of its own: site_lead_card places it, unless an entry names its record too.
    `theirs`: record -> someone else's pull request."""
    out, repo_of, recs, ended = {}, {}, {}, {}
    for r in merged["candidates.json"] + merged["others.json"]:
        for d in r.get("dirs") or [r["dir"]]:
            repo_of.setdefault(d, r.get("repo") or "")
    on_ci = {(repo_of.get(g["dir"], ""), g["board"]) for g in merged["groups.json"] if g["group"][0] == "ci" and g.get("board")}
    for n in ("candidates.json", "others.json"):
        out[n] = []
        for r in merged[n]:
            group, board, more = site_place(r, prs, states)
            k = (r.get("repo") or "", board)
            if more.get("done") and k in on_ci:
                group, more = ["others", "fixed-here"], {}
            if "ended" in more:
                ended[k] = more.pop("ended")
            r = dict(r, **({"board": board} if "board" in r or board else {}), group=list(group), **more)
            if group == ["board", ""]:
                recs.setdefault(k, []).append(r)
            out[n].append(r)
    cards = {(repo_of.get(g["dir"], ""), g["board"]): g for g in merged["groups.json"] if g["group"] == ["board", ""]}
    groups = [g for g in merged["groups.json"] if g["group"] != ["board", ""]]
    groups += [dict(cards[k], group=["analyzed", ""], ended=what) for k, what in ended.items()]
    held = {(r.get("repo") or "", r.get("board")) for n in out for r in out[n] if r.get("board") and r["group"][0] in ("board", "analyzed")}
    groups += [x for x in (site_lead_card(g, prs, states, theirs or {}) for g in merged["groups.json"]
                           if g.get("type") == "branch" and g["board"] and (g["repo"], g["board"]) not in held) if x]
    for (repo, board), rows in recs.items():
        dirs = list(dict.fromkeys(d for r in rows for d in r.get("dirs") or [r["dir"]]))
        g = cards.get((repo, board))
        if g:
            dirs = list(dict.fromkeys((g.get("dirs") or [g["dir"]]) + dirs))
        else:
            named = {r.get("cause") for r in rows} - {"", None}
            d, slug = next(((d, s) for d in dirs for s, c in (causes.get(d) or {}).items() if c.get("board") == board), None) or next(
                ((d, s) for s in named for d in dirs if len(named) == 1 and s in (causes.get(d) or {})), (dirs[0], ""))
            c = causes[d][slug] if slug else {}
            g = {"id": f"{d}/{slug or board}", "dir": d, "board": board, "prompt": "",
                 "type": "state-leak" if any(r.get("class") == "state-leak" for r in rows) else "flaky",
                 **{f: c.get(f, "") for f in ("title", "mechanism", "confidence", "fix_idea", "ticket")}, "evidence": c.get("evidence", [])}
            dirs.sort(key=lambda x: x != d)
        fold = ["board", fix_fold(board, rows, prs, states)]
        for r in rows:
            r["group"] = fold
        ids = sorted({f"{r['test']}#{r['sig']}" for r in rows})
        g = dict(g, group=fold, members=ids, entries=len(ids), open_tests=sum(not r.get("done") for r in rows),
                 failures=sum(int(r.get("occurrences") or 0) for r in rows), last_seen=max(r.get("last_seen") or "" for r in rows),
                 branches=sorted({b for r in rows for b in r.get("branches") or []}, key=lambda b: (branch_version(b), b)))
        groups.append(dict(g, dirs=dirs) if len(dirs) > 1 else g)
    sort_cards(groups)
    return {**out, "groups.json": groups}


def tracked_state_dirs(here):
    """The state directories next to the script whose scan.json git tracks (selftest/configs/ is deeper, so not one)."""
    r = subprocess.run(["git", "-C", here, "ls-files", "-z", "--", ":(glob)*/scan.json"], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"pages: git cannot list the scan directories: {r.stderr.strip()}")
    return sorted(os.path.join(here, os.path.dirname(f)) for f in r.stdout.split("\0") if f)


def cmd_pages(args, here=None):
    """The Candidates site in --out: the page (board/pages/) and, under data/, candidates.json, others.json, groups.json
    ({"meta": {...}, "rows": [...]}, the merged rows of board_merge; the sections of COUNTED are only counted, in the `counted` of
    others.json's `meta`) and pipe.json (the `pipe` counts per directory). Built from the tracked state directories not on hold; none may have an uncommitted
    change; manual.json is never written. Nothing is written when a text matches PRIVATE_TEXT."""
    here = here or os.path.dirname(os.path.abspath(__file__))
    page_dir = os.path.join(here, "..", "board", "pages")
    dirs = tracked_state_dirs(here)
    if not dirs:
        sys.exit(f"pages: no tracked scan directory under {here}: the site is built in an analysis repository")
    commit, dirty = build_provenance(dirs, here)
    if dirty != "false":
        status = subprocess.run(["git", "-C", here, "status", "--porcelain", "--untracked-files=all", "--", *dirs],
                                capture_output=True, text=True).stdout
        sys.exit(f"pages: the scan directories differ from the commit: commit or set aside these files first\n{status}")
    dirs = [d for d in dirs if not on_hold(d)]  # nothing of a repository on hold is published
    prs, fixes = pull_requests(os.path.join(here, "pull-requests.json")), fix_states(os.path.join(here, "fix-states.json"))
    marks = {BUILD_MARK: commit, **{ICON_MARKS[k]: v for k, v in icon_colors(os.path.join(here, "site.json")).items()}}
    pipe = []
    for d in with_progress("pages: scan directories", dirs):
        _ACTIVE_STEPS[-1].note = os.path.basename(d)
        a = argparse.Namespace(dir=d, repo=None, kb=None, keep_inputs=True)
        load_repo_config(a)
        cmd_classify(a)
        a.classified = True
        cmd_candidates(a)
        pipe.append({"dir": os.path.basename(d), "repo": REPO, **pipe_counts(a)})
    merged, real = board_merge(dirs)
    merged = site_fix_cards(merged, {os.path.basename(d): jload(os.path.join(d, "causes.json"), {}) or {} for d in dirs},
                            prs, fixes["states"], fixes["theirs"])
    head = subprocess.run(["git", "-C", here, "symbolic-ref", "--short", "-q", "HEAD"], capture_output=True, text=True)
    slug = os.environ.get("GITHUB_REPOSITORY", "")
    meta = {"commit": commit, "branch": head.stdout.strip(), "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "repository": f"https://github.com/{slug}" if re.fullmatch(r"[\w.-]+/[\w.-]+", slug) else ""}
    ruled = [r for r in merged["others.json"] if r["group"] == ["others", "ruled"]]  # after site_fix_cards, which moves some
    merged["others.json"] = [r for r in merged["others.json"] if r["group"] != ["others", "ruled"]]
    data = {}
    for n in BOARD_FILES:
        rows = [board_row(r) for r in merged[n]]
        for r in rows:
            if n == "groups.json":
                r["card_id"] = r.pop("id")
            if r["group"][1:] == ["open-elsewhere"]:
                if r["board"] in fixes["theirs"]:
                    r["other_pr"] = fixes["theirs"][r["board"]]
            elif r.get("board") in prs and r["group"][1:] != ["fixed-elsewhere"]:  # there, the change that fixed it is linked
                r["pr"] = prs[r["board"]]
        data[n] = {"meta": dict(meta, records=len(rows)), "rows": rows}
    data["groups.json"]["meta"]["states_read_on"] = fixes["read_on"]
    data["others.json"]["meta"]["counted"] = dict(zip(COUNTED, (counted(real), counted(ruled))))
    data["pipe.json"] = {"meta": dict(meta, records=len(pipe)), "rows": pipe}
    page = {}
    for n in PAGE_FILES:
        with open(os.path.join(page_dir, n), encoding="utf-8") as f:
            page[n] = f.read()
        for mark, value in marks.items():
            page[n] = page[n].replace(mark, value)
    hits = private_texts({**data, **page})
    if hits:
        sys.exit("pages: nothing written, private text in what the site would publish: "
                 + "; ".join(f"{w.lstrip('/')}: {t[:12]}…" for w, t in hits[:10]))
    os.makedirs(os.path.join(args.out, "data"), exist_ok=True)
    for n, text in page.items():
        with open(os.path.join(args.out, n), "w", encoding="utf-8") as f:
            f.write(text)
    for n, d in data.items():
        with open(os.path.join(args.out, "data", n), "w", encoding="utf-8") as f:
            f.write('{"meta": ' + json.dumps(d["meta"], ensure_ascii=False) + ',\n"rows": [\n' + ",\n".join(
                json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for r in d["rows"]) + "\n]}\n")
        print(f"{os.path.join(args.out, 'data', n)}: {len(d['rows'])} rows", file=sys.stderr)


PENDING_FAILURES = 2  # a cause with fewer failures is not pending: the fixer gate's minimum (FIXER.md)


def pending_work(merged):
    """{directory: count} of what waits for someone in the merged rows of board_merge, under the directory of each row's primary
    copy: the cards with no board record and PENDING_FAILURES failures or more (a CI card unless parked), the entries to
    triage, the verdicts with no cause, and the failures back after a fix. Merged, so a cause two directories share counts once."""
    n = {}
    def add(r):
        n[r["dir"]] = n.get(r["dir"], 0) + 1
    for g in merged["groups.json"]:
        if not g["board"] and g["failures"] >= PENDING_FAILURES and g["group"] != ["ci", "parked"]:
            add(g)
    for name in ("candidates.json", "others.json"):
        for r in merged[name]:
            if r["group"] in (["todo", "ci"], ["todo", "nocause"], ["regressed", "again"]) or (
                    name == "candidates.json" and r["group"][0] == "todo"):  # others.json: the single-branch noise
                add(r)
    return n


def dir_pipe(d):
    """(directory name, repository, pipe_counts) of a state directory, its out/candidates written. Inputs are not."""
    a = argparse.Namespace(dir=d, repo=None, kb=None, keep_inputs=True)
    load_repo_config(a)
    cmd_classify(a)
    a.classified = True
    cmd_candidates(a)
    return os.path.basename(d), REPO, pipe_counts(a)


def scanned_at(scan):
    """scan.json's `scanned_at` (UTC time of the last scan), or "" when it is missing or older than `until`: a window set by
    hand (path B) leaves it behind. One day of slack: `until` is a day of the scanner's own time zone."""
    import datetime as dt
    at, until = scan.get("scanned_at") or "", scan.get("until") or ""
    if at and until and at[:10] < str(dt.date.fromisoformat(until) - dt.timedelta(days=1)):
        return ""
    return at


def utc_now():
    import datetime as dt
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def repo_pipes(dirs):
    """{repository: {to_classify, candidates, alerts, again, pending, at, scanned_at, dirs}} over the state directories `dirs`: the `pipe`
    field of each repository's board document, and `again`, the failures back after a fix (board/refresh.py dates need it). `at`: the oldest `until`; `scanned_at`: the oldest one, absent when a
    directory has none. Writes in out/ only. Four processes: each holds one directory's
    configuration, which is global."""
    from concurrent.futures import ProcessPoolExecutor
    out, repo_of = {}, {}
    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        for name, repo, n in pool.map(dir_pipe, dirs):
            repo_of[name] = repo
            r = out.setdefault(repo, {"to_classify": 0, "candidates": 0, "alerts": 0, "again": 0, "pending": 0, "at": n["until"],
                                    "scanned_at": n["scanned_at"], "dirs": []})
            r["to_classify"] += n["to_classify"]
            r["candidates"] += n["candidates"]
            r["alerts"] += n["alerts"]
            r["at"] = min(r["at"], n["until"])
            r["scanned_at"] = min(r["scanned_at"], n["scanned_at"])  # "" when one has none
            r["dirs"].append(name)
    merged = board_merge(dirs)[0]
    for d, k in pending_work(merged).items():
        out[repo_of[d]]["pending"] += k
    for r in merged["candidates.json"] + merged["others.json"]:
        if r["group"] == ["regressed", "again"]:
            out[repo_of[r["dir"]]]["again"] += 1
    for r in out.values():
        if not r["scanned_at"]:
            del r["scanned_at"]
    return out


def all_pipes(dirs, held=False):
    """The lines of `pipe --all`: repo_pipes by repository, then those on hold, with `on_hold` and, unless `held`, no count."""
    days = {d: on_hold(d) for d in dirs}
    lines = [{"repo": repo, **r} for repo, r in sorted(repo_pipes([d for d in dirs if held or not days[d]]).items())]
    names = {os.path.basename(d): day for d, day in days.items() if day}
    if held:
        for r in lines:
            r.update({"on_hold": names[n] for n in r["dirs"] if n in names})
        return sorted(lines, key=lambda r: ("on_hold" in r, r["repo"]))
    left = {}
    for d in sorted(d for d in dirs if days[d]):
        repo = jload(os.path.join(d, "scan.json"), {}).get("repo") or DEFAULT_REPO
        left.setdefault(repo, {"repo": repo, "on_hold": days[d], "dirs": []})["dirs"].append(os.path.basename(d))
    return lines + [r for _, r in sorted(left.items())]


def pipe_counts(args):
    """out/backlog.json -> {to_classify, candidates, alerts, until, scanned_at}: what waits for a triage in this state dir (the site's Scans table;
    the board reads repo_pipes). Counted among the entries `candidates` lists (same scopes and single-branch noise filter),
    with no board record: to_classify = class unknown and status new; candidates = class flaky, status new or regressed. alerts: the open ones (alert_states, wontfix_repeats, new_infra)."""
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    causes = load_causes(args)
    scan = jload(p(args, "scan.json"), {}) or {}
    skip = tuple(scan.get("out_of_scope_branches", []))
    cutoff = watch_cutoff(scan)
    items = [(eid, e, scope, occ, None) for eid, e in sorted(backlog.items())
             for scope, occ in candidate_scopes(e, skip, cutoff)]
    maintained = re.compile(CFG.get("maintained_branches_regex") or (
        "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$" if scan.get("maintained_branches")
        else DEFAULT_MAINTAINED))
    noise = single_branch_noise(items, passed_ids(load_ledger(args), load_allruns(args)),
                                int(scan.get("candidate_min_branches") or 0), maintained)
    listed = {eid for eid, e, scope, occ, _ in items if (eid, scope) not in noise}
    n = {"to_classify": 0, "candidates": 0, "alerts": sum(a["state"] == "open" for a in alert_states(args)) + len(wontfix_repeats(backlog))
         + len(new_infra(backlog, skip))}
    for eid in listed:
        e = backlog[eid]
        cls, status = e.get("classification_override") or e["classification"], e.get("status", "new")
        if effective_board(e, causes):
            continue
        if cls == "unknown" and status == "new":
            n["to_classify"] += 1
        elif cls in TEST_CLASSES and status in ("new", "regressed"):
            n["candidates"] += 1
    return {**n, "until": scan.get("until") or "", "scanned_at": scanned_at(scan)}


def cmd_pipe(args):
    if args.all:
        for r in all_pipes(tracked_state_dirs(os.path.dirname(os.path.abspath(__file__))), args.held):
            print(json.dumps(r))
    else:
        print(json.dumps(pipe_counts(args), sort_keys=True))


def cmd_all(args):
    cmd_parse(args)
    cmd_classify(args)
    cmd_report(args)
    cmd_candidates(args)


def set_scan_value(path, key, value):
    """Write one top-level string value of scan.json and leave every other byte of the file as it is (a hand-kept
    layout survives); a missing key is added before the closing brace. The same key may also be nested
    (known_breakages has its own `until`). Stops when the value cannot be written without changing another."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    data = json.loads(text)
    want = {**data, key: value}
    if key in data:
        rx = re.compile(r'(\n\s*"' + re.escape(key) + r'"\s*:\s*)"[^"\\]*"')
        for m in rx.finditer(text):  # nested ones too: the top-level one is the one that gives `want`
            new = text[:m.start()] + m.group(1) + json.dumps(value) + text[m.end():]
            if json.loads(new) == want:
                break
        else:  # on one line, or not a string: adding it would leave two
            sys.exit(f"{path}: {key!r} is there but not on its own line with a string value: set it by hand")
    else:
        i = text.rstrip().rfind("}")
        m = re.search(r'\n(\s*)"', text)
        body = text[:i].rstrip()
        new = (body + ("" if body.endswith("{") else ",") + f'\n{m.group(1) if m else " "}"{key}": {json.dumps(value)}\n'
               + text[i:])
        if json.loads(new) != want:
            sys.exit(f"{path}: could not set {key!r} without changing other values: not written")
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)


SCAN_MARK = "scan start "  # cache/collect-progress.log: scan-report counts the fetch errors after the last one


def cmd_scan(args):
    """The scan recipe, each step once: collect (failed runs, every run, re-runs) from `--overlap` days before the previous scan.json
    `until`, since a run can end late and a re-run keeps its run's creation date; parse; resolve --full-logs, for the jobs parse
    could not attribute, then parse for the logs it stored; classify; link --quick; report; candidates. Only `until` and
    `scanned_at` (and `since` on a first scan) are written into scan.json, the file's layout kept."""
    import datetime as dt
    scan_path = p(args, "scan.json")
    scan = jload(scan_path, {}) or {}
    prev = args.since or scan.get("until")
    if not prev:
        sys.exit("scan: scan.json has no `until` (a first scan): give --since")
    if bool(args.archive_month) != bool(args.archive_dir):
        sys.exit("scan: --archive-month and --archive-dir go together")
    if args.archive_month:
        archive_dest(args.archive_month, args.archive_dir)  # before the scan, not after an hour of it
        archived_members(archive_path(args, args.archive_month, args.archive_dir))
    if args.until < prev:
        sys.exit(f"scan: --until {args.until} is before the start {prev}")
    start = str(dt.date.fromisoformat(prev) - dt.timedelta(days=args.overlap)) if scan.get("until") else prev
    if scan.get("since"):
        start = min(max(start, scan["since"]), prev)
    base = {**vars(args), "branches": [], "refresh": False, "force": False, "all_runs": False, "reruns": False,
            "workflows": scan.get("workflows") or WORKFLOWS, "events": scan.get("events") or ["push"]}
    if on_gitlab():
        base["skip_branches"] = scan.get("out_of_scope_branches") or []

    def step(label, fn, **options):
        print(f"scan: {label}", file=sys.stderr)
        with RunStep(f"scan: {label}"):
            return fn(argparse.Namespace(**options))
    progress(args, f"{SCAN_MARK}{start}..{args.until}")
    step(f"collect {start}..{args.until}", cmd_collect, **{**base, "since": start, "until": args.until, "parts": {"failed", "all", "reruns"}})
    if not scan.get("since"):
        set_scan_value(scan_path, "since", start)
    set_scan_value(scan_path, "until", max(args.until, scan.get("until") or ""))
    set_scan_value(scan_path, "scanned_at", utc_now())
    plain = {**vars(args), "kb": args.kb, "full": False}
    resolve = {**plain, "log_urls": None, "jobs": None, "no_gh": False, "refetch": False, "full_logs": True,
               "parallel": args.jobs, "keep_rows": True}
    link = {**plain, "classes": list(LINK_CLASSES), "refresh": False, "quick": True, "match": None, "sleep": None,
            "all_entries": False, "dry_run": False}

    step("parse", cmd_parse, **plain)
    if step("resolve --full-logs", cmd_resolve, **resolve):
        step("parse the logs it stored", cmd_parse, **plain)
    step("classify", cmd_classify, **plain)
    step("link --quick", cmd_link, **link)
    step("report", cmd_report, **plain)
    step("candidates", cmd_candidates, **plain)
    if args.extract:
        step("extract", cmd_extract, **{**plain, "refresh": False})
    if args.archive_month:
        archive_logs(args, args.archive_month, args.archive_dir)


# ---------------------------------------------------------------- next
def spread(cards, n):
    """`n` of `cards` (ranked best first), over as many stacks as possible and as evenly: one per stack and round, the
    stacks in the order of their best card."""
    queues = {}
    for c in cards:
        queues.setdefault(c["stack"], []).append(c)
    picks = []
    while len(picks) < n and any(queues.values()):
        picks += [q.pop(0) for q in queues.values() if q][:n - len(picks)]
    return picks


def open_prs(repo, tests):
    """Open pull requests of `repo` whose text names a test method of `tests` (3 at most), whoever wrote them; None when
    the search failed. A name found proves nothing: FIXER-CASES.md, "Someone else's pull request"."""
    found = {}
    for t in list(dict.fromkeys(re.split(r"::|#| ", x)[1 if "::" in x else 0] for x in tests))[:3]:
        try:
            got = json.loads(gh("-X", "GET", "search/issues", "-f", f"q=repo:{repo} is:pr is:open {t}", "-f", "per_page=5"))
        except (RuntimeError, ValueError):
            return None
        for i in got.get("items") or []:
            found[i["number"]] = {"number": i["number"], "title": i["title"][:100], "author": i["user"]["login"], "draft": bool(i.get("draft"))}
    return [found[k] for k in sorted(found)]


def next_cards(dirs, scans, rows, patterns, only=()):
    """(eligible, single, setup, parked): the cause cards a fixer can take, ranked by failures then last failure. `rows`: the merged
    rows of board_merge. eligible: PENDING_FAILURES failures or more, no board record, in a directory whose scan.json names its
    `stack`; single: one failure whose text a pattern row knows (the gate's other way in); setup: eligible but for the stack;
    parked: every card of a directory whose scan.json says `parked`, a reason."""
    out = {"eligible": [], "single": [], "setup": [], "parked": []}
    texts = {}
    for r in rows["candidates.json"] + rows["others.json"]:
        texts.setdefault((r["dir"], r.get("cause")), []).append(f"{r.get('test')} {r.get('excerpt')}")
    for g in rows["groups.json"]:
        scan = scans[g["dir"]]
        slug = g.get("id", "").split("/")[-1]
        repo = scan.get("repo") or DEFAULT_REPO
        if g["type"] == "branch" or not g["prompt"] or g["board"] or (only and not is_named(scan, only)):
            continue
        if scan.get("parked"):  # the user wants no new fix there for now
            out["parked"].append({"cause": f"{g['dir']}/{slug}", "stack": scan.get("stack") or "", "failures": g["failures"],
                                  "last_seen": g["last_seen"], "why": scan["parked"]})
            continue
        c = {"cause": f"{g['dir']}/{slug}", "stack": scan.get("stack") or "", "repo": repo, "title": g["title"], "type": g["type"],
             "failures": g["failures"], "last_seen": g["last_seen"], "tests": g["members"][:3], "entries": g["entries"],
             "ticket": g["ticket"]}
        if g["failures"] < PENDING_FAILURES:
            text = " ".join(texts.get((g["dir"], slug), []))
            c["pattern"] = next((os.path.relpath(path, os.path.dirname(dirs)) for path, row in patterns
                                 if any(f in text for f in row[3])), "")
            if c["pattern"] and c["stack"]:
                out["single"].append(c)
        else:
            out["eligible" if c["stack"] else "setup"].append(c)
    for cards in out.values():
        cards.sort(key=lambda c: (-c["failures"], [-ord(x) for x in c["last_seen"]]))
    return out["eligible"], out["single"], out["setup"], out["parked"]


def branch_picks(scans, rows, only=()):
    """The red branches with a cause and no board record, red for the longest first: never among the picks, where their failures, a
    whole job each, would push every flake out. `stack` is "" where one has to be set up first."""
    out = []
    for g in rows["groups.json"]:
        scan = scans[g["dir"]]
        if g["type"] == "branch" and not g["board"] and not scan.get("parked") and (not only or is_named(scan, only)):
            out.append({"cause": f"{g['dir']}/{g['id'].split('/')[-1]}", "stack": scan.get("stack") or "", "repo": g["repo"], "title": g["title"],
                        "tests": g["members"][:3], "entries": g["entries"], "ticket": g["ticket"], **g["lead"]})
    return sorted(out, key=lambda c: (c["since"], c["cause"]))


def split_held(scans, only):
    """({repository on hold: day}, names of the directories left out). A repository named in `only` is on hold and still
    offered: the user asked for it."""
    held = {n: s for n, s in scans.items() if s.get("on_hold") and (not only or is_named(s, only))}
    return ({s.get("repo") or DEFAULT_REPO: s["on_hold"] for _, s in sorted(held.items())},
            {n for n, s in scans.items() if s.get("on_hold") and not (only and is_named(s, only))})


def cmd_next(args):
    """What to fix next, as JSON (the /flaky-next skill): `picks` (--parallel of them, spread over the stacks), `alternates`, `setup`
    (causes of repositories with no stack yet), `on_hold` and counts. --prompt <dir>/<cause>: the fixer's start prompt instead."""
    here = os.path.dirname(os.path.abspath(__file__))
    dirs = tracked_state_dirs(here)
    if args.prompt:
        name, _, slug = args.prompt.partition("/")
        d = os.path.join(here, name)
        if d not in dirs:
            sys.exit(f"next: no state directory {name!r}")
        dir_pipe(d)
        card = next((g for g in jload(os.path.join(d, "out", "candidates", "groups.json"), []) if g["id"] == slug), None)
        if not card or card["type"] == "ci":
            sys.exit(f"next: {args.prompt} is no open cause of a test")
        print(card_prompt(card, REPO, f"flaky-scan/{name}", *fixer_template(), board=args.board or ""), end="")
        return
    scans = {os.path.basename(d): jload(os.path.join(d, "scan.json"), {}) for d in dirs}
    held, out = split_held(scans, args.repo or ())
    dirs = [d for d in dirs if os.path.basename(d) not in out]
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        list(pool.map(dir_pipe, dirs))
    rows = board_merge(dirs)[0]
    eligible, single, setup, parked = next_cards(here, scans, rows, pattern_rows(default_kb()), args.repo or ())
    picks = spread(eligible, args.parallel)
    left = [c for c in eligible if c not in picks]
    shown = picks + spread(left, 3) + single[:1]
    if not args.no_gh:
        for c in shown:
            c["open_prs"] = open_prs(c["repo"], c["tests"])
    print(json.dumps({"picks": picks, "alternates": shown[len(picks):], "eligible": len(eligible),
                      "stacks": len({c["stack"] for c in eligible}), "single": len(single), "branch": branch_picks(scans, rows, args.repo or ()),
                      "parked": {c["stack"]: c["why"] for c in parked}, "on_hold": held,
                      "setup": [{k: c[k] for k in ("cause", "repo", "failures", "title")} for c in setup]}, indent=1, ensure_ascii=False))


# ---------------------------------------------------------------- scan-all
SCAN_ALL_EVERY = 30  # seconds between two status blocks
SCAN_ALL_MAX = 6  # scans at a time: the largest classifies hold a gigabyte each


def main_checkout(top):
    """The repository's main checkout, `top` itself when it is no linked worktree."""
    first = claim_git(top, "worktree", "list", "--porcelain").stdout.split("\n")[0]
    return first[len("worktree "):] if first.startswith("worktree ") else top


def clones_beside(top):
    """{owner/repo in lowercase: (path, remote)} of the clones next to `top`: any remote counts, `upstream` first.
    A linked worktree (.git is a file) is not a clone of its own."""
    out = {}
    parent = os.path.dirname(os.path.realpath(top))
    for path in (os.path.join(parent, n) for n in sorted(os.listdir(parent))):
        if not os.path.isdir(os.path.join(path, ".git")):
            continue
        # the addresses as written: `git remote -v` gives them after the url.<base>.insteadOf rules
        rows = claim_git(path, "config", "--get-regexp", r"^remote\..*\.url$").stdout.split("\n")
        for key, url in (r.split(" ", 1) for r in rows if " " in r):
            remote = key[len("remote."):-len(".url")]
            m = re.search(r"[:/]([^/:]+/[^/:]+?)(?:\.git)?/?$", url)
            if m and (m[1].lower() not in out or remote == "upstream" != out[m[1].lower()][1]):
                out[m[1].lower()] = (path, remote)
    return out


def copy_newer(src, dst):
    """Copy the files of `src` that `dst` lacks or holds older, each in one move; how many. Never an older over a newer."""
    import shutil
    n = 0
    for root, _, files in os.walk(src):
        to = os.path.join(dst, os.path.relpath(root, src))
        os.makedirs(to, exist_ok=True)
        for f in files:
            a, b = os.path.join(root, f), os.path.join(to, f)
            if os.path.exists(b) and os.stat(b).st_mtime_ns >= os.stat(a).st_mtime_ns:
                continue
            fd, tmp = tempfile.mkstemp(dir=to, prefix=".copy-")
            os.close(fd)
            shutil.copy2(a, tmp)
            os.replace(tmp, b)
            n += 1
    return n


def scan_lanes(dirs):
    """The state directories grouped by repository, the largest group first (its scan ends last). In a group, one that
    takes its decisions from another (inherit_decisions_from) comes after it."""
    groups = {}
    for d in dirs:
        scan = jload(os.path.join(d, "scan.json"), {}) or {}
        groups.setdefault((scan.get("repo") or d).lower(), []).append((bool(scan.get("inherit_decisions_from")), d))

    def size(group):
        files = (os.path.join(d, "failures.jsonl") for _, d in group)
        return sum(os.path.getsize(f) for f in files if os.path.exists(f))
    return [[d for _, d in sorted(g)] for g in sorted(groups.values(), key=lambda g: (-size(g), g[0][1]))]


def report_figures(text):
    """A scan-report in one line: what was added, and the failed runs it does not explain."""
    def added(label):
        m = re.search(rf"^- `?{re.escape(label)}`?: .*?added (\d+)", text, re.M)
        return m[1] if m else "?"
    odd = re.search(r"DISAGREE: (\d+) runs", text)
    other = len(re.findall(r"DISAGREE", text)) - bool(odd)
    return (f"+{added('runs.jsonl')} runs, +{added('Failure records')} failure records, +{added('Backlog')} entries"
            + (f", {odd[1]} runs to explain" if odd else "") + (f", {other} other DISAGREE" if other else ""))


def last_line(path):
    """The last line of a log, "" when there is none yet."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 2000))
            lines = f.read().decode("utf-8", "replace").strip().split("\n")
        return lines[-1][:110]
    except OSError:
        return ""


def self_cmd(*argv):
    """The command line of this script with `argv`, imported as a module: Python keeps its compiled form, where running the
    file compiles its 12,000 lines again (0.8 s) each time."""
    code = "import sys; sys.path.insert(0, sys.argv.pop(1)); import flaky_scan; sys.exit(flaky_scan.main())"
    return [sys.executable, "-c", code, os.path.dirname(os.path.abspath(__file__)), *argv]


def in_lanes(lanes, parallel, one, every=None, tick=None):
    """one(directory) for each directory of each lane (scan_lanes), `parallel` lanes at a time; one that returns False stops its lane,
    whose next directories read its decisions. Returns the directories not reached. `tick(lanes left)` every `every` seconds."""
    from concurrent.futures import ThreadPoolExecutor, wait

    def lane(dirs):
        for n, d in enumerate(dirs):
            if one(d) is False:
                return dirs[n + 1:]
        return []
    with ThreadPoolExecutor(parallel) as pool:
        left = done = [pool.submit(lane, dirs) for dirs in lanes]
        while left:
            left = wait(left, timeout=every).not_done
            if left and tick:
                tick(len(left))
    return [d for x in done for d in x.result()]


def cmd_scan_all(args, here=None, run=None):
    """`scan --extract`, then `scan-report`, of every state directory but those on hold (`"nightly": false` ones included),
    --parallel repositories at a time. Commits nothing: the triage comes first.
    The clones next to the main checkout are fetched once and passed as --repo. scan-report compares with the commit of the
    start, so a directory can be committed while the others run. In a linked worktree, the caches go to the main checkout.
    --out holds a log and a report per directory, and `done`: the same command again takes up what is not in it."""
    import concurrent.futures as cf
    import datetime as dt
    here = here or os.path.dirname(os.path.abspath(__file__))
    if not 1 <= args.parallel <= SCAN_ALL_MAX:
        sys.exit(f"scan-all: --parallel goes from 1 to {SCAN_ALL_MAX}")
    until = args.until or dt.datetime.now(dt.timezone.utc).date().isoformat()

    def run_(d, name, *cmd):
        with open(os.path.join(args.out, f"{name}.{cmd[0]}.log"), "w", encoding="utf-8") as err, \
             open(os.path.join(args.out, f"{name}.{cmd[0]}.out"), "w", encoding="utf-8") as out:
            return subprocess.run(self_cmd("--dir", d, *cmd), stdout=out, stderr=err).returncode
    todo, held, first, known = {}, [], [], set()
    for d in tracked_state_dirs(here):
        scan, name = jload(os.path.join(d, "scan.json"), {}) or {}, os.path.basename(d)
        known.add(name)
        if args.dirs and name not in args.dirs:
            continue
        if scan.get("on_hold") and not args.dirs:
            held.append(name)
        elif not scan.get("until"):
            first.append(name)
        else:
            todo[d] = (scan.get("repo") or "", max(until, scan["until"]))
    if set(args.dirs or ()) - known:
        sys.exit(f"scan-all: no such state directory: {', '.join(sorted(set(args.dirs) - known))}")
    top, base = (claim_git(here, "rev-parse", x).stdout.strip() for x in ("--show-toplevel", "HEAD"))
    os.makedirs(args.out, exist_ok=True)
    done_file, start_file = os.path.join(args.out, "done"), os.path.join(args.out, "base")
    if os.path.exists(start_file):  # taken up again: the scans already there are compared with the first start
        with open(start_file, encoding="utf-8") as f:
            base, was = f.read().split()
        if was != until:
            sys.exit(f"scan-all: {args.out} holds the scans to {was}, not {until}: --until {was} goes on with them, another --out starts anew")
    else:
        with open(start_file, "w", encoding="utf-8") as f:
            f.write(f"{base} {until}\n")
    before = set()
    if os.path.exists(done_file):
        with open(done_file, encoding="utf-8") as f:
            before = {l.split(":")[0] for l in f if l.strip()}
    main = main_checkout(top)
    clones = clones_beside(main)
    lanes = scan_lanes([d for d in todo if os.path.basename(d) not in before])
    names = [os.path.basename(d) for lane in lanes for d in lane]
    for label, some in (("On hold, not scanned", held), ("Never scanned, scan it alone with --since", first),
                        ("Done before", sorted(before & {os.path.basename(d) for d in todo}))):
        if some:
            print(f"{label}: {', '.join(some)}", flush=True)
    if run is None:
        left = subprocess.run(["gh", "api", "rate_limit", "--jq", ".resources.core.remaining"], capture_output=True, text=True)
        print(f"GitHub calls left this hour: {left.stdout.strip() or 'unknown'}", flush=True)
    print(f"{len(names)} directories to {until}, {args.parallel} at a time, logs in {args.out}", flush=True)
    run = run or run_
    now, bad, lock, t0 = {}, [], threading.Lock(), time.time()

    def fetch(repo):
        path, remote = clones[repo]
        shallow = claim_git(path, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"  # hides regressions
        # the commit graph makes each ancestry question of classify some 50 times faster
        r = claim_git(path, "fetch", "-q", "--write-commit-graph", *(["--unshallow"] if shallow else []), remote)
        if r.returncode:
            print(f"warning: {path}: git fetch {remote} failed, used as it is: {' '.join(r.stderr.split())[:200]}", flush=True)

    def one(d):
        name, (repo, to), start = os.path.basename(d), todo[d], time.time()
        clone = clones.get(repo.lower())
        for cmd in (["scan", "--until", to, "--extract", *(["--repo", clone[0]] if clone else [])],
                    ["scan-report", "--base", base]):
            now[name] = cmd[0]
            if run(d, name, *cmd):
                with lock:
                    bad.append(name)
                    print(f"FAILED {name}: {cmd[0]}: {last_line(os.path.join(args.out, f'{name}.{cmd[0]}.log'))}", flush=True)
                return False
        if os.path.realpath(main) != os.path.realpath(top) and os.path.isdir(os.path.join(d, "cache")):
            copy_newer(os.path.join(d, "cache"), os.path.join(main, os.path.relpath(d, top), "cache"))
        with open(os.path.join(args.out, f"{name}.scan-report.out"), encoding="utf-8") as f:
            line = f"{name}: {report_figures(f.read())}, {time.time() - start:.0f} s"
        with lock:
            with open(done_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            print(f"done {line}", flush=True)
        return True

    def guarded(d):
        name = os.path.basename(d)
        try:
            return one(d)
        except Exception as e:
            with lock:
                bad.append(name)
                print(f"FAILED {name}: {type(e).__name__}: {e}", flush=True)
            return False
        finally:
            now.pop(name, None)

    def status(left):
        if args.quiet:
            return
        with lock:
            print(f"-- {(time.time() - t0) / 60:.0f} min, {len(lanes) - left} of {len(lanes)} repositories done", flush=True)
            for n, step in sorted(now.items()):
                print(f"   {n}, {step}: {last_line(os.path.join(args.out, f'{n}.{step}.log'))}", flush=True)
    with cf.ThreadPoolExecutor(args.parallel) as pool:
        list(pool.map(fetch, sorted({todo[d][0].lower() for l in lanes for d in l} & set(clones))))
    bad += [os.path.basename(d) for d in in_lanes(lanes, args.parallel, guarded, SCAN_ALL_EVERY, status)]
    search = os.path.join(here, ".cache", "search")
    if os.path.realpath(main) != os.path.realpath(top) and os.path.isdir(search):
        copy_newer(search, os.path.join(main, os.path.relpath(search, top)))
    print(f"{len(names) - len(set(bad))} of {len(names)} directories scanned in {(time.time() - t0) / 60:.0f} min"
          + (f"; not done: {', '.join(sorted(set(bad)))}. The same command takes them up again" if bad else ""), flush=True)
    return 1 if bad else 0


# ---------------------------------------------------------------- nightly
SCAN_FILES = ("scan.json", "runs.jsonl", "allruns.jsonl", "failures.jsonl", "manual.json", "resolve.json", "RESOLVE.md")


def cmd_nightly(args, here=None, run=None):
    """`scan` of every state directory but those on hold or of scan.json `"nightly": false`, then one commit on main (--push).
    --dirs names one on hold: it is scanned.
    --parallel repositories at a time (scan_lanes: the directories of one repository follow each other). The one scanned
    longest ago goes first, the largest first among those of one day, and none starts after --minutes, so a night cut short
    is made up for by the next. One whose scan fails goes back to its committed files, and the exit code is 1; the others are committed.
    A push that main rejects merges it: in a conflict on manual.json main's copy wins (a claim, a verdict) and the
    directory is linked and classified again; any other conflict pushes nothing (exit code 2)."""
    here = here or os.path.dirname(os.path.abspath(__file__))
    parallel, lock = getattr(args, "parallel", 1), threading.Lock()

    def run_(d, *a):
        """One command, its lines printed as they come, each with its directory's name: several run at a time."""
        with subprocess.Popen(self_cmd("--dir", d, *a), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              encoding="utf-8", errors="replace") as proc:
            for line in proc.stdout:
                with lock:
                    print(f"{os.path.basename(d)}: {line}", end="", flush=True)
        return proc.returncode
    run = run or run_

    def git(*a, check=True):
        r = claim_git(here, *a)
        if check and r.returncode:
            sys.exit(f"nightly: git {a[0]} failed: {' '.join(r.stderr.split())}")
        return r.stdout.strip() if check else r
    dirs, held = [], []
    for d in tracked_state_dirs(here):
        scan = jload(os.path.join(d, "scan.json"), {}) or {}
        if scan.get("on_hold") and not args.dirs:
            held.append(os.path.basename(d))
        elif scan.get("nightly", True) and scan.get("until") and not scan.get("gitlab"):
            dirs.append((scan.get("scanned_at") or "", d, max(args.until, scan["until"])))  # scanned by hand today: not back
    until_of = {d: until for _, d, until in dirs if not args.dirs or os.path.basename(d) in args.dirs}
    day_of = {d: at[:10] for at, d, _ in dirs}
    lanes = sorted(scan_lanes(list(until_of)), key=lambda lane: min(day_of[d] for d in lane))  # stable: the largest first
    start, done, bad, late = time.time(), [], [], []

    def one(d):
        name, before = os.path.basename(d), count_lines(os.path.join(d, "failures.jsonl"))
        if time.time() - start > args.minutes * 60:
            late.append(name)
            return
        if run(d, "scan", "--until", until_of[d], "--overlap", str(args.overlap), "--extract"):
            with lock:  # git's index has one writer at a time
                tracked = [f for f in SCAN_FILES if git("ls-files", "--", os.path.join(d, f))]
                git("checkout", "-q", "HEAD", "--", *(os.path.join(d, f) for f in tracked))
            for f in set(SCAN_FILES) - set(tracked):
                if os.path.exists(os.path.join(d, f)):
                    os.remove(os.path.join(d, f))
            bad.append(name)
            return
        done.append((name, count_lines(os.path.join(d, "failures.jsonl")) - before))
    in_lanes(lanes, parallel, one)
    for names in (done, bad, late):
        names.sort()
    new = {n: k for n, k in done if k}
    lines = [f"Nightly scan to {args.until}: {len(done)} directories, {sum(new.values())} new failure records"
             + (f" ({', '.join(f'{n} {k}' for n, k in sorted(new.items()))})" if new else "")]
    lines += [f"Failed, left as they were: {', '.join(bad)}"] * bool(bad) + [f"No time left for: {', '.join(late)}"] * bool(late)
    lines += [f"On hold, not scanned: {', '.join(held)}"] * bool(held)
    code = 1 if bad else 0
    if args.push and done:
        def add(names):
            git("add", "--", *(os.path.join(here, n, f) for n in names for f in SCAN_FILES if os.path.exists(os.path.join(here, n, f))))
        add([n for n, _ in done])
        git("commit", "-q", "--no-gpg-sign", "-m", f"[A] Nightly scan {args.until}: {sum(new.values())} new failure records")
        for _ in range(PUSH_ATTEMPTS):
            if git("push", "-q", "origin", "HEAD:refs/heads/main", check=False).returncode == 0:
                lines.append("Pushed.")
                break
            git("fetch", "-q", "origin", "main")
            if git("merge", "-q", "--no-edit", "FETCH_HEAD", check=False).returncode:
                clash = git("diff", "--name-only", "--diff-filter=U", "--relative").split("\n")
                if any(os.path.basename(f) != "manual.json" for f in clash):
                    git("merge", "--abort", check=False)
                    lines.append(f"Not pushed: conflict with main in {', '.join(clash)}")
                    code = 2
                    break
                names = [os.path.dirname(f) for f in clash]
                git("checkout", "-q", "--theirs", "--", *(os.path.join(here, f) for f in clash))
                if any(run(os.path.join(here, n), *a) for n in names for a in (("all",), ("link", "--quick"), ("all",))):
                    git("merge", "--abort", check=False)
                    lines.append(f"Not pushed: {', '.join(names)} could not be classified again after the merge")
                    code = 2
                    break
                add(names)
                git("commit", "-q", "--no-gpg-sign", "--no-edit")
        else:
            lines.append("Not pushed: main refused every attempt")
            code = 2
    text = "\n\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")
    return code


def count_lines(path):
    if not os.path.exists(path):
        return 0
    with open(path, "rb") as f:
        return sum(1 for _ in f)


# ---------------------------------------------------------------- rebuild-check
REBUILD_INPUTS = ("failures.jsonl", "runs.jsonl", "allruns.jsonl", "scan.json", "manual.json")


def rebuild_diff(src, from_cache=False):
    """Rebuild backlog.json of state directory `src` from its inputs only, in an empty temp dir: parse (no cache)
    + classify, no --repo. Return the ids that differ from src/out/backlog.json, plus
    "manual.json: <id>" for each manual.json id with no failures.jsonl record.
    from_cache: the parse reads src/cache and is strict (see cmd_parse), and the list starts with the
    failures.jsonl records and runs.jsonl rows that only one side has ("<file> committed only: …" / "rebuilt only")."""
    import shutil
    import tempfile

    def lines(dir_, name):
        ns_ = argparse.Namespace(dir=dir_)
        rows = load_failures(ns_) if name == "failures.jsonl" else load_ledger(ns_).values()
        return {json.dumps(r, sort_keys=True, ensure_ascii=False) for r in rows}
    with tempfile.TemporaryDirectory() as root:
        tmp = os.path.join(root, os.path.basename(os.path.normpath(src)))
        os.makedirs(tmp)
        sib = sibling_dir(argparse.Namespace(dir=src))
        if sib:
            os.makedirs(os.path.join(root, os.path.basename(sib)), exist_ok=True)
            for name in ("manual.json", "causes.json"):
                if os.path.exists(os.path.join(sib, name)):
                    shutil.copy(os.path.join(sib, name), os.path.join(root, os.path.basename(sib)))
        for name in REBUILD_INPUTS:
            if os.path.exists(os.path.join(src, name)):
                shutil.copy(os.path.join(src, name), tmp)
        if from_cache:
            os.symlink(os.path.join(src, "cache"), os.path.join(tmp, "cache"))  # parse and classify only read it
        ns = argparse.Namespace(dir=tmp, repo=None, strict=from_cache, full=True, parse_cache=False)
        cmd_parse(ns)
        cmd_classify(ns)
        new = jload(os.path.join(tmp, "out", "backlog.json"), {}) or {}
        recorded = {entry_id(r) for r in load_failures(ns)}  # broken runs leave some out of the backlog
        files = []
        for name, label in (("failures.jsonl", lambda r: f"job {r['job_id']} {r['key']}#{r['sig']}"),
                            ("runs.jsonl", lambda r: f"run {r['run_id']}")) if from_cache else ():
            was, now = lines(src, name), lines(tmp, name)
            files += sorted(f"{name} {side}: {label(json.loads(l))}"
                            for side, only in (("committed only", was - now), ("rebuilt only", now - was)) for l in only)
    old = jload(os.path.join(src, "out", "backlog.json"), {}) or {}
    manual = jload(os.path.join(src, "manual.json"), {}) or {}

    def dump(e):
        return json.dumps(e, indent=1, sort_keys=True, ensure_ascii=False)
    return (files + sorted(i for i in set(old) | set(new) if dump(old.get(i)) != dump(new.get(i)))
            + [f"manual.json: {i}" for i in sorted(set(manual) - set(new) - recorded)])


def cmd_rebuild_check(args):
    """Is out/backlog.json what failures/runs/allruns.jsonl + scan.json + manual.json alone give? Prints differing ids.
    --from-cache: are failures.jsonl and runs.jsonl also what today's parser gives from the cached job logs?"""
    missing = [n for n in ("scan.json", "failures.jsonl", "manual.json") if not os.path.exists(p(args, n))]
    if missing:
        raise SystemExit(f"rebuild-check {args.dir}: missing {', '.join(missing)}")
    scope = ""
    if args.from_cache:
        jobs = {r["job_id"] for r in load_failures(args)}
        tails = {j for j in jobs if (jload(p(args, "cache", "jobs", f"{j}.json"), {}) or {}).get("truncated")}
        checked = {j for j in jobs if log_file(args, j)} - tails
        if not checked:
            raise SystemExit(f"rebuild-check {args.dir} --from-cache: no full job log of failures.jsonl in "
                             f"{p(args, 'cache')} (the cache is git-ignored: run it where `collect` ran)")
        rest = len(jobs) - len(checked)
        scope = f" ({len(checked)} of {len(jobs)} jobs re-parsed from the cache{f'; {rest} not checked' if rest else ''})"
    ensure_out(args, keep_inputs=True)
    ids = rebuild_diff(os.path.abspath(args.dir), args.from_cache)
    for i in ids:
        print(i)
    print(f"rebuild-check {args.dir}: {'identical' if not ids else f'{len(ids)} entries differ'}{scope}", file=sys.stderr)
    if ids:
        raise SystemExit(1)


# ---------------------------------------------------------------- scan-report
REPORT_INPUTS = REBUILD_INPUTS + ("causes.json",)


def git_show(dir_, rev, name):
    """Bytes of <dir>/<name> at `rev`, or None when the file is not in that commit."""
    r = subprocess.run(["git", "-C", dir_, "show", f"{rev}:./{name}"], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def rebuilt_state(root, src, rev=None):
    """Copy the inputs of state dir `src` (at git `rev`, else as on disk) into root/<name>, the sibling's decisions
    beside it, then parse (no cache), classify and candidates there. Returns the copy's path."""
    def read(dir_, name):
        if rev:
            return git_show(dir_, rev, name)
        path = os.path.join(dir_, name)
        return open(path, "rb").read() if os.path.exists(path) else None
    sib = sibling_dir(argparse.Namespace(dir=src))
    for dir_, names in ((src, REPORT_INPUTS), (sib, ("manual.json", "causes.json"))):
        if not dir_:
            continue
        dest = os.path.join(root, os.path.basename(os.path.normpath(dir_)))
        os.makedirs(dest, exist_ok=True)
        for name in names:
            data = read(dir_, name)
            if data is not None:
                with open(os.path.join(dest, name), "wb") as f:
                    f.write(data)
    tmp = os.path.join(root, os.path.basename(os.path.normpath(src)))
    if not os.path.exists(os.path.join(tmp, "scan.json")):
        with open(os.path.join(tmp, "scan.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
    ns = argparse.Namespace(dir=tmp, repo=None, strict=False, full=True, parse_cache=False, kb=None)
    load_repo_config(ns)
    cmd_parse(ns)
    cmd_classify(ns)
    cmd_report(ns)
    cmd_candidates(ns)
    return tmp


def record_lines(read):
    """Second source of the failure records, from the state dir's own files (`read(name)` -> bytes or None: at a commit
    or on disk), not from the rebuilt copy: each failure line, per job id, joined by hand with its job line and its
    runs.jsonl row (RUN_FIELDS), as text; a whole-record line (older layout) counts as itself."""
    def lines(name):
        return [json.loads(l) for l in (read(name) or b"").decode("utf-8").splitlines() if l.strip()]
    runs = {r["run_id"]: {k: r[k] for k in RUN_FIELDS if k in r and (k != "base" or r[k])} for r in lines("runs.jsonl")}
    rows = lines("failures.jsonl")
    jobs = {o["job_id"]: o for o in rows if "jobs" not in o and "key" not in o}
    out, at = set(), {}  # at: a job and its run as text, once for all its failures
    for o in rows:
        if "jobs" in o:
            fields = json.dumps({k: v for k, v in o.items() if k != "jobs"}, sort_keys=True)
            for jid in o["jobs"]:
                if jid not in at:
                    at[jid] = json.dumps([jobs.get(jid), runs.get((jobs.get(jid) or {}).get("run_id"))], sort_keys=True)
                out.add((fields, at[jid]))
        elif "key" in o:
            out.add(json.dumps(o, sort_keys=True))
    return out


def backlog_rows(d):
    """Second source of the backlog: out/BACKLOG.md (written by `report`) as {(test, sig): (class, status)}."""
    path = os.path.join(d, "out", "BACKLOG.md")
    out = {}
    for l in (open(path, encoding="utf-8") if os.path.exists(path) else []):
        if re.match(r"\| \d+ \| ", l):
            c = [x.strip() for x in re.split(r"(?<!\\)\|", l.rstrip("\n"))[1:-1]]
            out[(c[1].strip("`"), c[2])] = (c[3].strip("*"), (c[-1].split() or [""])[0])
    return out


def month_rates(rows):
    """{YYYY-MM: (completed, green after a re-run, failed)} of allruns.jsonl rows; completed = success or failure."""
    out = {}
    for r in rows:
        if r.get("conclusion") not in ("success", "failure"):
            continue
        m = out.setdefault((r.get("created_at") or "")[:7], [0, 0, 0])
        m[0] += 1
        m[1] += r["conclusion"] == "success" and (r.get("run_attempt") or 1) > 1
        m[2] += r["conclusion"] == "failure"
    return {k: tuple(v) for k, v in sorted(out.items())}


def fetch_errors(args):
    """`collect` fetch errors since the last `scan` (cache/collect-progress.log after its last SCAN_MARK line): by HTTP
    status from the `error` lines, and the jobs those lines name that still have no cached log. None without a marker.
    The progress lines' "N errors" come from the counter that writes the `error` lines: no second count."""
    path = p(args, "cache", "collect-progress.log")
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines() if os.path.exists(path) else []
    start = max((i for i, l in enumerate(lines) if l[9:].startswith(SCAN_MARK)), default=None)
    if start is None:
        return None
    by, jobs = {}, set()
    for l in lines[start + 1:]:
        body = l[9:]
        if body.startswith("error "):
            m = re.search(r"HTTP (\d{3})|\((\d{3})\)", body)
            code = (m.group(1) or m.group(2)) if m else "no HTTP status"
            by[code] = by.get(code, 0) + 1
            j = re.match(r"error job (\d+):", body)
            if j:
                jobs.add(int(j.group(1)))
    return by, sum(1 for j in jobs if not log_file(args, j))


RESOLVE_FETCH_OK = (None, "gh api ok", "HTTP 200", "no URL and --no-gh")


def resolve_fetch_errors(args):
    """(fetch errors of the last `resolve`, from resolve.json, among the jobs it asked for; those jobs that have no full log in cache/, or None
    without a cache: the second count, read from the files a fetch writes), or None without resolve.json."""
    rows = jload(p(args, "resolve.json"), None)
    if rows is None:
        return None
    asked = jload(p(args, "cache", "resolve-asked.json"), None)
    if asked is not None:  # the rows `scan` kept from before may have no log here
        rows = [r for r in rows if r["job_id"] in set(asked)]

    def full(jid):
        path = p(args, "cache", "full", f"{jid}.log")
        return (os.path.exists(path) and os.path.getsize(path) > 0) or (jload(p(args, "cache", "jobs", f"{jid}.json"), {})
                                                                         or {}).get("full")
    missing = (sum(1 for r in rows if r.get("fetch") != "no URL and --no-gh" and not full(r["job_id"]))
               if os.path.isdir(p(args, "cache", "jobs")) else None)
    return sum(1 for r in rows if r.get("fetch") not in RESOLVE_FETCH_OK), missing


REPORT_JOBS = 4  # gh calls at a time for the 90 days scan-report lists: with four repositories at once, 8 was refused (2026-12-31)


def extra_workflow_reruns(args, scan, since, until):
    """{workflow: {YYYY-MM: runs green after a re-run}} of scan.json `report_workflows` (list_runs); no log is fetched."""
    out = {}
    for wf in scan.get("report_workflows") or []:
        months = out.setdefault(wf, {})
        for r in (r for runs in list_runs([wf], scan.get("events") or ["push"], since, until, REPORT_JOBS).values() for r in runs.values()):
            if r["conclusion"] == "success" and r["run_attempt"] > 1:
                months[r["created_at"][:7]] = months.get(r["created_at"][:7], 0) + 1
    return out


def api_failed_runs(scan, since, until):
    """{run_id: {date, created_at, event, branch, base}} of the runs of scan.json `workflows` and `events` that the
    runs API lists as failed now (their latest attempt), created from `since` to `until` (list_runs); `branch` as run_branch labels it, `base` None (api_bases sets
    the ones needed)."""
    out = {}
    if on_gitlab():  # `tests`: whether a test job failed in it (collect reads no other)
        return {r["id"]: {"date": r["created_at"][:10], "created_at": r["created_at"], "event": r["event"],
                          "base": r.get("base"), "branch": r["branch"], "tests": bool(gitlab_test_jobs(scan, r))}
                for r in gitlab_runs(scan, since, until) if r["conclusion"] == "failure"}
    listed = list_runs(scan.get("workflows") or [], scan.get("events") or ["push"], since, until, REPORT_JOBS)
    for r in (r for runs in listed.values() for r in runs.values() if r["conclusion"] == "failure"):
        out[r["id"]] = {"date": r["created_at"][:10], "created_at": r["created_at"], "event": r["event"], "base": None, "branch": run_branch(r)}
    return out


def api_bases(args, api, ledger, listed):
    """Set, as collect does (add_bases), the PR base of the pull_request runs of `api` that runs.jsonl does not hold
    and allruns.jsonl gives no base: the ones a base out of scope may explain. Returns them."""
    return add_bases(args, [a for rid, a in api.items() if a["event"] == "pull_request" and rid not in ledger
                            and not (listed.get(rid) or {}).get("base")])


FAILED_RUN_EXPECTED = ("out_of_scope_branches", "not failed in the runs API now",
                       "created after the last run allruns.jsonl lists", "no failed test job")


def failed_runs_by_day(api, ledger, listed, scan, since, until):
    """Report lines: per UTC day of since..until, the failed runs `api` lists (api_failed_runs) against the runs.jsonl
    rows of conclusion failure of the same workflows and events, each difference named by run. Expected differences:
    a branch out of scope (collect skips it), a run re-run green since `collect` (the API reports its latest attempt)
    and a run created after the last one allruns.jsonl lists; any other is a gap of the collect."""
    wfs, evs = set(scan.get("workflows") or []), set(scan.get("events") or (GITLAB_EVENTS if on_gitlab() else ["push"]))
    skip = scan.get("out_of_scope_branches") or []
    mine = {rid for rid, r in ledger.items() if r.get("conclusion") == "failure" and (on_gitlab() or r.get("workflow") in wfs)
            and r.get("event") in evs and since <= (r.get("date") or "")[:10] <= until}
    last_listed = max((r.get("created_at") or "" for r in listed.values()), default="")

    def why(rid):
        a, own = api.get(rid), listed.get(rid) or {}
        if a is None:
            return "not failed in the runs API now"
        if out_of_scope(skip, a["branch"], a.get("base") or own.get("base")):
            return "out_of_scope_branches"
        if a.get("tests") is False:
            return "no failed test job"
        if rid in ledger:
            return f"runs.jsonl conclusion {ledger[rid].get('conclusion')}"
        if not own and a.get("created_at", "") > last_listed:
            return "created after the last run allruns.jsonl lists"
        return f"in allruns.jsonl ({own.get('conclusion')}), no runs.jsonl row" if own else "not in allruns.jsonl"
    days = {}
    for rid, a in api.items():
        days.setdefault(a["date"], (set(), set()))[0].add(rid)
    for rid in mine:
        days.setdefault(ledger[rid]["date"][:10], (set(), set()))[1].add(rid)
    rows, unexplained = [], 0
    for d in sorted(days):
        a, m = days[d]
        if a == m:
            continue
        reasons = {}
        for rid in sorted(a ^ m):
            reasons.setdefault(why(rid), []).append(rid)
        unexplained += sum(len(v) for k, v in reasons.items() if k not in FAILED_RUN_EXPECTED)
        rows.append(f"| {d} | {len(a)} | {len(m)} | " + "; ".join(
            f"{'API' if v[0] in a else 'runs.jsonl'} only, {k}: {len(v)} ({', '.join(map(str, v[:3]))}{' ...' if len(v) > 3 else ''})"
            for k, v in sorted(reasons.items())) + " |")
    verdict = ("agree: every difference is expected" if not unexplained
               else f"DISAGREE: {unexplained} runs not explained, investigate before writing it down")
    out = [f"- {since}..{until}, scan.json workflows and events: runs API {len(api)} failed runs, runs.jsonl {len(mine)} "
           f"rows of conclusion failure; {len(days) - len(rows)} days agree, {len(rows)} differ ({verdict}). Second "
           "method: the runs API queried now; expected differences are a branch in out_of_scope_branches, a run "
           "re-run green since `collect` and a run created after the last one allruns.jsonl lists."]
    if rows:
        out += ["| day | runs API | runs.jsonl | differences |", "|---|---|---|---|"] + rows
    return out


def cmd_scan_report(args):
    """The totals of a SCAN-<date>.md, each with a second count: the state dir as it is against `--base` (default HEAD).
    Both sides are rebuilt from their inputs alone in a temp dir (no --repo), so the backlog and candidate counts are
    like for like. In the state dir only the git-ignored out/ is written, when stale (rebuild-check reads it), never
    an input, manual.json or out/STAMP; the runs API count adds PR lookups to cache/prs/, as collect does."""
    import tempfile
    src = os.path.abspath(args.dir)
    rev = args.base
    scan = jload(p(args, "scan.json"), {}) or {}
    out = [f"## Totals (against {rev}; each count, then its second method)"]

    def agree(ok):
        return "agree" if ok else "DISAGREE: investigate before writing it down"
    for name, idf in (("runs.jsonl", "run_id"), ("allruns.jsonl", "run_id")):
        old_b, new_b = git_show(src, rev, name) or b"", open(p(args, name), "rb").read() if os.path.exists(p(args, name)) else b""
        old = {json.loads(l)[idf]: l for l in old_b.decode().splitlines() if l.strip()}
        new = {json.loads(l)[idf]: l for l in new_b.decode().splitlines() if l.strip()}
        added, lost = sorted(set(new) - set(old)), sorted(set(old) - set(new))
        changed = sorted(i for i in set(old) & set(new) if old[i] != new[i])
        plus = len(set(new_b.decode().splitlines()) - set(old_b.decode().splitlines()) - {""})
        minus = len(set(old_b.decode().splitlines()) - set(new_b.decode().splitlines()) - {""})
        out.append(f"- `{name}`: {len(old)} -> {len(new)} rows, added {len(added)}, lost {len(lost)}, changed {len(changed)}"
                   + (f" ({', '.join(map(str, changed[:5]))}{'…' if len(changed) > 5 else ''})" if changed else "")
                   + f". Duplicate-id check, not an independent count (with unique run ids it always agrees), lines only "
                     f"one side has: +{plus} -{minus} "
                     f"({agree(plus == len(added) + len(changed) and minus == len(lost) + len(changed))}).")
    with tempfile.TemporaryDirectory() as r1, tempfile.TemporaryDirectory() as r2:
        was, now = rebuilt_state(r1, src, rev), rebuilt_state(r2, src)
        load_repo_config(args)

        def recs(d):
            """The records as (failure, job and run) pairs of texts, one text shared by all that hold it."""
            text, failures = lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False), load_grouped(argparse.Namespace(dir=d))
            at = {id(job): text(job) for _, jobs in failures for job in jobs}
            return {(f, at[id(job)]) for fields, jobs in failures for f in [text(fields)] for job in jobs}

        ro, rn = recs(was), recs(now)
        on_disk = lambda name: open(p(args, name), "rb").read() if os.path.exists(p(args, name)) else None
        lo, ln = record_lines(lambda name: git_show(src, rev, name)), record_lines(on_disk)
        out.append(f"- Failure records: {len(ro)} -> {len(rn)}, added {len(rn - ro)}, lost {len(ro - rn)}. Second method, "
                   f"the state dir's own failures.jsonl and runs.jsonl lines (at {rev}, on disk), joined by hand: "
                   f"{len(lo)} -> {len(ln)}, added "
                   f"{len(ln - lo)}, lost {len(lo - ln)} ({agree((len(ln - lo), len(lo - ln)) == (len(rn - ro), len(ro - rn)))}).")
        bo = jload(os.path.join(was, "out", "backlog.json"), {}) or {}
        bn = jload(os.path.join(now, "out", "backlog.json"), {}) or {}
        cls = lambda e: e.get("classification_override") or e["classification"]
        both = set(bo) & set(bn)
        moved = sorted(i for i in both if cls(bo[i]) != cls(bn[i]))
        status = sorted(i for i in both if bo[i].get("status") != bn[i].get("status"))
        added = sorted(set(bn) - set(bo))
        by_cls = {}
        for i in added:
            by_cls[cls(bn[i])] = by_cls.get(cls(bn[i]), 0) + 1
        mo, mn = backlog_rows(was), backlog_rows(now)
        both2 = set(mo) & set(mn)
        by_cls2 = {}
        for k in set(mn) - set(mo):
            by_cls2[mn[k][0]] = by_cls2.get(mn[k][0], 0) + 1
        second = (len(set(mn) - set(mo)), by_cls2, sum(mo[k][0] != mn[k][0] for k in both2),
                  sum(mo[k][1] != mn[k][1] for k in both2), len(set(mo) - set(mn)))
        totals = {}
        for e in bn.values():
            totals[cls(e)] = totals.get(cls(e), 0) + 1
        out.append(f"- Backlog: {len(bo)} -> {len(bn)}, added {len(added)} {dict(sorted(by_cls.items()))}, reclassified "
                   f"{len(moved)}, status changed {len(status)}, lost {len(set(bo) - set(bn))}; now "
                   f"{', '.join(f'{k} {v}' for k, v in sorted(totals.items()))}. Consistency check, same source (BACKLOG.md is "
                   f"rendered from backlog.json): "
                   f"{len(mo)} -> {len(mn)}, added {second[0]} {dict(sorted(by_cls2.items()))}, reclassified {second[2]}, "
                   f"status changed {second[3]}, lost {second[4]} ("
                   f"{agree(second == (len(added), by_cls, len(moved), len(status), len(set(bo) - set(bn))))}).")
        for i in moved:
            out.append(f"  - reclassified `{i}`: {cls(bo[i])} -> {cls(bn[i])} ({bn[i]['reason']})")
        briefs = lambda d: {f for f in os.listdir(os.path.join(d, "out", "candidates")) if f.endswith(".md")} - {"README.md"}
        fo, fn = briefs(was), briefs(now)
        named = lambda d: {r["file"] for r in jload(os.path.join(d, "out", "candidates", "candidates.json"), []) or []}
        jo, jn = named(was), named(now)
        out.append(f"- Candidate files: {len(fo)} -> {len(fn)}, added {len(fn - fo)}, removed {len(fo - fn)}. "
                   f"Consistency check, same source (candidates writes both): the files candidates.json names: "
                   f"{len(jo)} -> {len(jn)}, added {len(jn - jo)}, removed "
                   f"{len(jo - jn)} ({agree((len(jn - jo), len(jo - jn)) == (len(fn - fo), len(fo - fn)))}).")
        out += [f"  - added `{f}`" for f in sorted(fn - fo)] + [f"  - removed `{f}`" for f in sorted(fo - fn)]
    errs = fetch_errors(args)
    if errs is None:
        out.append("- Fetch errors: not counted (no `scan` marker in cache/collect-progress.log).")
    else:
        by, missing = errs
        out.append(f"- Collect fetch errors since the last `scan` marker: {sum(by.values())}"
                   + (f" ({', '.join(f'{k}: {v}' for k, v in sorted(by.items()))})" if by else "")
                   + f"; {missing} job{'' if missing == 1 else 's'} named there still ha{'s' if missing == 1 else 've'} "
                     "no cached log (no independent second count: the per-run `N errors` come from the same counter).")
    rerr = resolve_fetch_errors(args)
    if rerr is None:
        out.append("- Resolve fetch errors: not counted (no resolve.json).")
    else:
        out.append(f"- Resolve fetch errors (resolve.json): {rerr[0]}. " + (
            "Second method: not counted (no cache/ here; run it where `resolve` ran)." if rerr[1] is None else
            f"Second method, its jobs with no full log in cache/: {rerr[1]} ({agree(rerr[0] == rerr[1])})."))
    out.append("## Checks")
    if any(log_file(args, r["job_id"]) for r in load_failures(args)):
        ensure_out(args, keep_inputs=True)
        fc = rebuild_diff(src, from_cache=True)
        plain = rebuild_diff(src)
        out.append(f"- `rebuild-check --from-cache`: {'identical' if not fc else f'{len(fc)} differ'}; second method, "
                   f"`rebuild-check` (the inputs alone): {'identical' if not plain else f'{len(plain)} differ'}.")
        out += [f"  - {l}" for l in (fc or plain)[:20]]
    else:
        out.append("- `rebuild-check --from-cache`: not run (no cached log of failures.jsonl here; run it where `collect` ran).")
    out.append("## Outcome, by month of the run's creation (allruns.jsonl)")
    out.append("| month | completed runs | green after a re-run | failed | runs.jsonl: green after a re-run, failed |")
    out.append("|---|---|---|---|---|")
    ledger = {}
    for r in load_ledger(args).values():
        m = ledger.setdefault((r.get("date") or "")[:7], [0, 0])
        m[0] += r.get("conclusion") == "success"
        m[1] += r.get("conclusion") == "failure"
    rates = month_rates(load_allruns(args).values())
    for m in sorted(set(rates) | set(ledger)):
        (n, g, f), (lg, lf) = rates.get(m, (0, 0, 0)), ledger.get(m, [0, 0])
        gap = " (allruns.jsonl misses runs of this month)" if lg > g or lf > f else ""
        pct = lambda x: f"{x} ({100 * x / n:.1f} %)" if n else "-"
        out.append(f"| {m} | {n} | {pct(g)} | {pct(f)} | {lg}, {lf}{gap} |")
    out.append("Second method: the last column counts runs.jsonl rows (a green-after-re-run row needs a failed earlier "
               "attempt with a log; a failed row, a fetched log), so it is at most the allruns.jsonl figure; more means "
               "`collect --all-runs` did not cover that month.")
    since = args.since or scan.get("since") or scan.get("until")
    if scan.get("report_workflows"):
        if args.no_gh:
            out.append("- scan.json report_workflows: not counted (--no-gh).")
        else:
            for wf, months in extra_workflow_reruns(args, scan, since, scan["until"]).items():
                out.append(f"- `{wf}`, runs green after a re-run, {since}..{scan['until']}: "
                           + (", ".join(f"{m} {n}" for m, n in sorted(months.items())) or "none")
                           + " (weekly API listings, no second method).")
    out.append("## Failed runs by day: runs API against runs.jsonl")
    if args.no_gh:
        out.append("- not counted (--no-gh).")
    elif not (since and scan.get("until") and (scan.get("workflows") or on_gitlab())):
        out.append("- not counted: scan.json has no since/until or no workflows.")
    else:
        api, ledger, listed = api_failed_runs(scan, since, scan["until"]), load_ledger(args), load_allruns(args)
        api_bases(args, api, ledger, listed)
        out += failed_runs_by_day(api, ledger, listed, scan, since, scan["until"])
    print("\n".join(out))


# ---------------------------------------------------------------- selftest
def put_failures(args, recs):
    """write_failures from records, one per failure and job, as a test writes them."""
    write_failures(args, grouped(recs))


def selftest_graphql_prs():
    """{check: passed} of pr_lists_graphql: what it stores, and what it leaves to REST."""
    asked, real_gh = [], gh
    pr = lambda n, owner, base: {"number": n, "baseRefName": base, "createdAt": f"2026-11-0{n}T00:00:00Z",
                                 "headRepositoryOwner": {"login": owner} if owner else None}
    by_head = {"fix": [pr(3, "Ann", "8.1"), pr(1, "ann", "7.4"), pr(2, "bob", "6.4")], "gone": [pr(1, "ann", "7.4"), pr(2, None, "6.4")],
               "main": [pr(1, "ann", "7.4")], "none": [pr(1, "bob", "7.4")]}

    def fake(*argv, raw=False):
        if argv[0] != "graphql":
            asked.append(next(a for a in argv if a.startswith("head="))[5:])
            return ""
        heads = [a.split("=", 1)[1] for a in argv if re.match(r"h\d+=", a)]
        asked.append(len(heads))
        return json.dumps({"data": {"repository": {f"p{i}": {"pageInfo": {"hasNextPage": h == "main"}, "nodes": by_head[h]}
                                                   for i, h in enumerate(heads)}}})
    try:
        globals()["gh"] = fake
        with tempfile.TemporaryDirectory() as fx:
            ns = argparse.Namespace(dir=fx, jobs=1)
            got = add_bases(ns, [{"event": "pull_request", "head_branch": h, "head_owner": "ann", "created_at": "2026-11-02T00:00:00Z"}
                                 for h in by_head])
            stored = jload(pr_list_path(ns, "ann:fix"))
    finally:
        globals()["gh"] = real_gh
    return {"GraphQL: one query, the owner's own PRs, oldest first": asked[0] == 4 and got[0]["base"] == "7.4" and stored == [
                {"number": 1, "base": "7.4", "created_at": "2026-11-01T00:00:00Z"}, {"number": 3, "base": "8.1", "created_at": "2026-11-03T00:00:00Z"}],
            "GraphQL: a fork that is gone, over 100 PRs, no match: over REST": asked[1:] == ["ann:gone", "ann:main", "ann:none"]}


def selftest_grouped():
    """{check: passed} of the failures as one item each: what is on file, what classify makes of it."""
    c = {}
    run = {"run_id": 1, "branch": "7.4", "workflow": "u.yml", "event": "push", "sha": "abc", "date": "2026-11-02"}
    rec = lambda job, excerpt, kind="unattributed", **more: {**run, "job_id": job, "job": "u", "key": "K", "kind": kind, "section": "none", "component": None,
                                                             "excerpt": excerpt, "sig": sig_of(kind, excerpt), **more}
    with tempfile.TemporaryDirectory() as fx:
        ns = argparse.Namespace(dir=fx, repo=None)
        jdump(os.path.join(fx, "scan.json"), {})
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(run) + "\n")
        put_failures(ns, [rec(3, "", raw="a line"), rec(2, "b"), rec(3, "b")])
        failures = load_grouped(ns)
        c["one item per failure, its jobs share one dict"] = [(x["excerpt"], [job["job_id"] for job in jobs]) for x, jobs in failures] == [
            ("", [3]), ("b", [2, 3])] and failures[0][1][0] is failures[1][1][1]
        by_text = lambda some: sorted(json.dumps(x) for x in some)
        c["records and back"] = by_text(grouped(load_failures(ns))) == by_text(failures) and not any("raw" in x for x, _ in failures)
        cmd_parse(ns)
        cmd_classify(ns)
        c["two failures of an entry in one job: the later line's excerpt"] = [
            o["excerpt"] for e in jload(os.path.join(fx, "out", "backlog.json")).values() for o in e["occurrences"]] == ["b", "b"]
        with tempfile.TemporaryDirectory() as ruled:
            two = argparse.Namespace(dir=ruled, repo=None)
            jdump(os.path.join(ruled, "scan.json"), {"known_breakages": [{"message": "^no ext", "label": "X"}]})
            with open(os.path.join(ruled, "runs.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps({**run, "run_id": n}) + "\n" for n in (1, 2))
            put_failures(two, [rec(20, "no ext", "test", key="A::t", component="src/A", run_id=2), rec(10, "no ext", "test", key="B::t", component="src/B")])
            cmd_classify(two)
            c["a rule's entry: the component of its first key"] = [
                (e["key"], e["component"]) for e in jload(os.path.join(ruled, "out", "backlog.json")).values()] == [("BREAKAGE X", "src/A")]
        cmd_parse(ns)
        with open(os.path.join(fx, "failures.jsonl"), encoding="utf-8") as f:
            text = f.read()
        c["no raw line kept"] = "raw" not in text
        jdump(os.path.join(fx, "cache", "runs", "1.json"), {"id": 1, "branch": "8.1", "created_at": "2026-11-02T00:00:00Z"})
        jdump(os.path.join(fx, "cache", "jobs", "9.json"), {"id": 9, "run_id": 1, "name": "u", "log_lines": 1})
        try:
            cmd_parse(ns)
            stop = ""
        except SystemExit as e:
            stop = str(e)
        with open(os.path.join(fx, "failures.jsonl"), encoding="utf-8") as f:
            c["a run whose branch is no longer the one on file stops the write"] = "has branch '7.4', runs.jsonl has '8.1'" in stop and f.read() == text
        # several logs at once: the same records as one after the other
        with tempfile.TemporaryDirectory() as many:
            one = argparse.Namespace(dir=many, repo=None)
            for n in range(PARSE_POOL_MIN + 2):
                save_job(one, 5, 50 + n, f"u{n}", f"There was 1 failure:\n\n1) A\\BTest::test{n}\nboom {n}\n", full=True)
            jobs = [jload(x) for x in sorted(glob.glob(os.path.join(many, "cache", "jobs", "*.json")))]
            c["logs parsed in several processes, in order"] = list(parsed_logs(one, jobs)) == [job_records(one, job) for job in jobs]
    return {f"grouped: {k}": v for k, v in c.items()}


def listing_answer(*argv, runs, total=None):
    """What `gh` gives list_runs for `runs`, newest first: the page asked, 100 runs each, its first line the count and the ids; or,
    with --paginate, every run."""
    text = lambda some: [json.dumps({"run_attempt": 1, "path": ".github/workflows/u.yml", "head_sha": "abc", **r}, ensure_ascii=False) for r in some]
    n = next((int(x[5:]) for x in argv if re.match(r"page=", x)), None)
    if n is None:
        return "\n".join(text(runs[:RUNS_API_LIMIT]))
    some = runs[100 * (n - 1):100 * n]
    return "\n".join([" ".join(map(str, [len(runs) if total is None else total, *(r["id"] for r in some)])), *text(some)])


def selftest_list_runs():
    """{check: passed} of list_runs and of what reads it: every page once, full weeks by day, nothing lost while runs arrive."""
    import contextlib
    import datetime as dt
    import io
    c, per_day, asked, late, real_gh, real_fetch = {}, {}, [], [], gh, fetch_runs

    def fake(*argv, raw=False):
        """The runs API for `per_day` ({day: runs}): ids day * 10000 + n, every 100th a green re-run, the others failed; `late`: runs
        created once a first page is read."""
        opts = dict(x.split("=", 1) for x in argv if re.match(r"(created|page|status)=", x))
        asked.append((opts["created"], opts.get("page")))
        since, until = opts["created"].split("..")
        runs = [{"id": int(d[-2:]) * 10000 + n, "head_branch": "7.4", "event": "push", "created_at": f"{d}T00:00:00Z", "display_title": "a\u2028b\u0085c",
                 "run_attempt": 1 if n % 100 else 2, "conclusion": "failure" if n % 100 else "success"}
                for d in sorted(per_day, reverse=True) if since <= d <= until for n in range(per_day[d])]
        c.setdefault("no status is asked of the API", True)
        c["no status is asked of the API"] &= "status" not in opts
        return listing_answer(*argv, runs=[r for r in late if len(asked) > 1 and since <= r["created_at"][:10] <= until] + runs)

    def listed(days, since="2026-11-01", until="2026-11-10", call=None):
        """(ids, calls, warnings) with `days` as the API's runs."""
        per_day.clear()
        per_day.update(days)
        asked.clear()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            got = (call or (lambda: list_runs(["u.yml"], ["push"], since, until)["u.yml", "push"]))()
        return got, list(asked), [x.strip() for x in err.getvalue().splitlines() if x.startswith("  ! ")]
    ids = lambda days: {int(d[-2:]) * 10000 + n for d, k in days.items() for n in range(k)}
    day = lambda n: f"2026-11-{n:02}..2026-11-{n:02}"
    weeks = ["2026-11-01..2026-11-07", "2026-11-08..2026-11-10"]
    try:
        globals()["gh"] = fake
        some = {"2026-11-01": 250, "2026-11-08": 3}
        got, q, warned = listed(some)
        c["each page of each week once, a line separator in a title"] = (set(got), q, warned) == (
            ids(some), [(weeks[0], "1"), (weeks[1], "1"), (weeks[0], "2"), (weeks[0], "3")], [])
        busy = {**{str(dt.date(2026, 11, d)): 240 for d in range(1, 8)}, "2026-11-09": 5}
        got, q, warned = listed(busy)
        c["a full week is read day by day"] = (set(got), warned) == (ids(busy), []) and sorted(q) == sorted(
            [(w, "1") for w in weeks] + [(day(d), str(n)) for d in range(1, 8) for n in (1, 2, 3)])
        got, q, warned = listed({"2026-11-03": 1200, "2026-11-04": 2}, until="2026-11-07")
        c["a full day is reported, its neighbours complete"] = len(got) == 1002 and warned == [
            "! u.yml push 2026-11-03: 1200 runs in one day, the runs API's limit is 1000: some may be missing"]
        for new in (1, 3):  # 200 runs announced on 2 pages: the oldest move to a third one
            late[:] = [{"id": 999000 + n, "created_at": "2026-11-01T01:00:00Z", "conclusion": "success"} for n in range(new)]
            c[f"{new} created while the pages are read: none lost"] = ids({"2026-11-01": 200}) <= set(listed({"2026-11-01": 200}, until="2026-11-07")[0])
        near = {str(dt.date(2026, 11, d)): 142 for d in range(1, 8)}  # 994 runs, then 1,004
        late[:] = [{"id": 999000 + n, "created_at": "2026-11-07T01:00:00Z", "conclusion": "success"} for n in range(10)]
        got, _, warned = listed(near, until="2026-11-07")
        c["a week that reaches the limit while it is read: by day, none lost"] = ids(near) <= set(got) and not warned
        late[:] = []
        got, _, _ = listed(busy, call=lambda: extra_workflow_reruns(None, {"report_workflows": ["u.yml"]}, "2026-11-01", "2026-11-10"))
        c["report_workflows: the re-runs by month"] = got == {"u.yml": {"2026-11": 22}}
        fetched = []
        globals()["fetch_runs"] = lambda args, runs, *a, **k: fetched.append({r["id"] for r in runs})
        reruns = {i for i in ids(busy) if i % 10000 % 100 == 0}
        with tempfile.TemporaryDirectory() as fx:
            ns = argparse.Namespace(dir=fx, branches=[], skip_branches=[], jobs=3, workflows=["u.yml"], events=["push"], force=False, refresh=False,
                                    since="2026-11-01", until="2026-11-10", all_runs=False, reruns=False)
            for options in ({}, {"reruns": True}, {"all_runs": True}, {"parts": {"failed", "all", "reruns"}}, {"skip_branches": ["7.4"]}):
                listed(busy, call=lambda: cmd_collect(argparse.Namespace(**{**vars(ns), **options})))
            c["collect: failed runs, re-runs, every run, or the three"] = fetched == [ids(busy) - reruns, reruns, set(), ids(busy), set()]
            c["collect: every run in allruns.jsonl"] = set(load_allruns(ns)) == ids(busy)
    finally:
        globals()["gh"], globals()["fetch_runs"] = real_gh, real_fetch
    return {f"list_runs: {k}": v for k, v in c.items()}


def cmd_selftest(args):
    """Parse <case>.log with the "parser" block of the scan.json directory that cases.json names for it, and compare
    with <case>.expected.json (--update rewrites them). selftest/ holds the method's cases, which read only configs
    under selftest/; the optional selftest-analysis/, same layout, holds the cases an analysis builds from its own CI
    logs, read against its state directories."""
    here = os.path.dirname(os.path.abspath(__file__))
    cases, failed = {}, []
    st = RunStep("selftest: checks").__enter__()  # to the end of the process
    for sub_ in ("selftest", "selftest-analysis"):
        base = os.path.join(here, sub_)
        own = jload(os.path.join(base, "cases.json"), {}) or {}
        for case in sorted(own):
            name = case if sub_ == "selftest" else f"{sub_}/{case}"
            cases[name] = own[case]
            if sub_ == "selftest" and not own[case].startswith("selftest/"):
                failed.append(name)
                print(f"FAIL {name}: a method case reads {own[case]}/scan.json, which the method does not own: give it "
                      "a config under selftest/configs/ or move it to selftest-analysis/", file=sys.stderr)
                continue
            scan = jload(os.path.join(here, own[case], "scan.json"), {}) or {}
            apply_parser_config(scan.get("parser") or {})
            with open(os.path.join(base, f"{case}.log"), encoding="utf-8") as f:
                got = parse_log(f.read())[0]
            exp_path = os.path.join(base, f"{case}.expected.json")
            if args.update:
                jdump(exp_path, got)
            elif got != jload(exp_path):
                failed.append(name)
                print(f"FAIL {name}:\n  expected {json.dumps(jload(exp_path), ensure_ascii=False)}\n  got      "
                      f"{json.dumps(got, ensure_ascii=False)}", file=sys.stderr)
    apply_parser_config({})
    # mass_failure_min_tests: commit-wide breakage decides only would-be-unknown entries
    def mo(sha, job, mass, t=0):
        return {"run_id": job, "job_id": job, "job": "Unit", "branch": "8.2", "sha": sha, "excerpt": "boom",
                "_mass": mass, "_t": t, "_series": 0, "_rerun": False}
    mass_cases = {
        "mass": (classify("A::t", "test", [mo("s1", 1, (5, 2))]), "real"),
        "one class": (classify("A::t", "test", [mo("s1", 1, (9, 1))]), "unknown"),
        "below": (classify("A::t", "test", [mo("s1", 1, (4, 2))]), "unknown"),
        "not every occurrence": (classify("A::t", "test", [mo("s1", 1, (5, 2)), mo("s2", 2, (1, 1), 3600)]), "unknown"),
        "recurrence stays flaky": (classify("A::t", "test", [mo("s1", 1, (5, 2)), mo("s2", 2, (5, 2), 3 * 86400)]), "flaky"),
        "owned": (classify("A::t", "test", [mo("s1", 1, (5, 2))], manual={"owner": "x"}), "unknown"),
        "off": (classify("A::t", "test", [mo("s1", 1, (5, 2))], rules={"mass_failure_min_tests": 0}), "unknown"),
        "re-run pass wins over a real pattern": (classify("A::t", "test", [
            dict(mo("s1", 1, (0, 0)), excerpt='Class "Vendor\\Missing" not found', _rerun=True),
            dict(mo("s2", 2, (0, 0)), excerpt='Class "Vendor\\Missing" not found')]), "flaky"),
        "a test's name speaks of deprecations, its message does not": (
            classify("A::testDeprecationIsLogged", "test", [mo("s1", 1, (0, 0))]), "unknown"),
        "a message about a deprecation": (classify("A::t", "test", [
            dict(mo("s1", 1, (0, 0)), excerpt="Method x() is deprecated")]), "real"),
        "real pattern without a re-run pass": (classify("A::t", "test", [
            dict(mo("s1", 1, (0, 0)), excerpt='Class "Vendor\\Missing" not found')]), "real"),
    }
    # recurrence_min_branches: a recurrence on feature/PR branches only needs that many branches, or a maintained one
    def ro(*branches):
        return [dict(mo(f"s{i}", i, (0, 0), i * 2 * 86400), branch=b) for i, b in enumerate(branches)]
    rec_cases = {
        "two PR branches, 2 days apart: unknown": (classify("A::t", "test", ro("a:fix", "b:feat")), "unknown"),
        "one occurrence on a maintained branch: flaky": (classify("A::t", "test", ro("a:fix", "7.4")), "flaky"),
        "4 feature branches: flaky": (classify("A::t", "test", ro("a:x", "b:x", "c:x", "d:x")), "flaky"),
        "recurrence_min_branches 0: flaky as before": (
            classify("A::t", "test", ro("a:fix", "b:feat"), rules={"recurrence_min_branches": 0}), "flaky"),
    }
    # fix_check date fallback: no fix commit, a merge date and scan.json base_branch
    def fo(rid, branch, date, base=None):
        return dict({"run_id": rid, "job_id": rid, "branch": branch, "sha": f"s{rid}", "date": date},
                    **({"base": base} if base else {}))
    fe = {"fixed_by": {"pr": 7, "merged_at": "2026-11-10T12:00:00Z"}, "occurrences": [
        fo(1, "develop", "2026-11-09"), fo(2, "develop", "2026-11-10"), fo(3, "develop", "2026-11-10"),
        fo(4, "develop", "2026-11-12"), fo(5, "feature/x", "2026-11-12", base="develop"), fo(6, "master", "2026-11-12")]}
    when = {2: "2026-11-10T11:00:00Z", 3: "2026-11-10T13:00:00Z"}
    fix_cases = {
        "after the merge on the base branch, PR and other branches apart": (
            fix_check(fe, None, {}, "develop", when), {"open_branches": [], "regressed_runs": [3, 4]}),
        "a bare merge date counts from the next day": (
            fix_check(dict(fe, fixed_by={"merged_at": "2026-11-10"}), None, {}, "develop", when),
            {"open_branches": [], "regressed_runs": [4]}),
        "no base_branch: nothing to check": (fix_check(fe, None, {}, "", when), {}),
        "no merge date: nothing to check": (fix_check(dict(fe, fixed_by={"pr": 7}), None, {}, "develop", when), {}),
        "a fix commit: the commit check, unchanged": (
            fix_check(dict(fe, fixed_by={"merged_at": "2026-11-10", "commits": {"develop": "abc"}}), None,
                      {"regressed_runs": [9]}, "develop", when), {"open_branches": [], "regressed_runs": [9]}),
    }
    ce = {"kind": "test", "classification": "flaky", "status": "fixed", "occurrences": [
        fo(1, "7.4", "2026-11-09"), fo(2, "x:y", "2026-11-10", base="7.4"), fo(3, "8.1", "2026-11-09")]}
    def cleared(until, *more):
        e = dict(ce, occurrences=ce["occurrences"] + list(more), fixed_by={
            "commits": {"8.2": "abc"}, "cleared": {"7.4": {"until": until, "why": "w"}}})
        e["fix_check"] = fix_check(e, None, {})
        return e["fix_check"]["open_branches"], [[o["run_id"] for o in occ] for _, occ in candidate_scopes(e)]
    fix_cases.update({
        "cleared: that branch only, PR base included": (cleared("2026-11-10"), (["8.1"], [[3]])),
        "cleared: a failure after the day raises it again, alone": (
            cleared("2026-11-10", fo(4, "7.4", "2026-11-11")), (["7.4", "8.1"], [[3, 4]])),
        "cleared: a day too early clears nothing later": (cleared("2026-11-09"), (["7.4", "8.1"], [[2, 3]])),
    })
    # end to end: a push on the base branch at 13:00 on the merge day (12:00), its run in runs.jsonl only
    import tempfile
    with tempfile.TemporaryDirectory() as fx:
        ns = argparse.Namespace(dir=fx, repo=None)
        jdump(os.path.join(fx, "scan.json"), {"base_branch": "develop"})
        run = {"date": "2026-11-10", "conclusion": "failure", "branch": "develop", "workflow": "u.yml", "event": "push"}
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=3, failed_job_ids=[31], parsed_job_ids=[31])) + "\n")
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=3, job_id=31, job="Unit", sha="s3", key="A::t", kind="test",
                                    section="failure", excerpt="boom", component="src/X")) + "\n")
        jdump(os.path.join(fx, "cache", "runs", "3.json"), {"id": 3, "created_at": "2026-11-10T13:00:00Z"})
        cmd_classify(ns)
        eid = next(iter(jload(os.path.join(fx, "out", "backlog.json"))))
        jdump(os.path.join(fx, "manual.json"), {eid: {"fixed_by": {"pr": 7, "merged_at": "2026-11-10T12:00:00Z"}}})
        cmd_classify(ns)
        fix_cases["the git-ignored cache/runs/ does not feed the date check"] = (
            jload(os.path.join(fx, "out", "backlog.json"))[eid]["fix_check"], {})
        # a later push run: regressed by date; a fix commit recorded afterwards must not inherit it, unchecked
        with open(os.path.join(fx, "runs.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=4, date="2026-11-12", failed_job_ids=[41], parsed_job_ids=[41])) + "\n")
        with open(os.path.join(fx, "failures.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=4, job_id=41, date="2026-11-12", job="Unit", sha="s4", key="A::t",
                                    kind="test", section="failure", excerpt="boom", component="src/X")) + "\n")
        cmd_classify(ns)
        by_date = jload(os.path.join(fx, "out", "backlog.json"))[eid]["fix_check"]
        man = jload(os.path.join(fx, "manual.json"))
        man[eid]["fixed_by"] = dict(man[eid]["fixed_by"], commits={"develop": "abc"})
        jdump(os.path.join(fx, "manual.json"), man)
        cmd_classify(ns)
        fix_cases["date runs never pass for a commit check (no --repo)"] = (
            (by_date, jload(os.path.join(fx, "out", "backlog.json"))[eid]["fix_check"]),
            ({"open_branches": [], "regressed_runs": [4]}, {"open_branches": [], "regressed_runs": []}))
    # time rules in UTC days, from committed dates only: upmerge = a series the same day, the day before or after;
    # recurrence = >= recurrence_min_hours / 24 days between the first and the last free failure
    def day_class(runs, cache=None, twins=()):
        """runs: (run id, branch, created_at or None for a run in runs.jsonl only, date) -> class of A::t. `twins`: the
        runs where a second job of the same name failed too."""
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f, \
                    open(os.path.join(fx, "allruns.jsonl"), "w", encoding="utf-8") as fa, \
                    open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as ff:
                for rid, branch, created, date in runs:
                    row = {"run_id": rid, "branch": branch, "workflow": "u.yml", "event": "push", "sha": f"s{rid}",
                           "date": date, "conclusion": "failure"}
                    jobs = [rid * 10, *([rid * 10 + 1] if rid in twins else [])]
                    f.write(json.dumps(dict(row, failed_job_ids=jobs, parsed_job_ids=jobs)) + "\n")
                    if created:
                        fa.write(json.dumps(dict(row, created_at=created, run_attempt=1)) + "\n")
                    for jid in jobs:
                        ff.write(json.dumps(dict(row, job_id=jid, job="Unit", key="A::t", kind="test", section="failure",
                                                 excerpt="boom", component="src/X")) + "\n")
            for rid, created in (cache or {}).items():
                jdump(os.path.join(fx, "cache", "runs", f"{rid}.json"), {"id": rid, "created_at": created})
            ns = argparse.Namespace(dir=fx, repo=None)
            cmd_classify(ns)
            return next(iter(jload(os.path.join(fx, "out", "backlog.json")).values()))["classification"]
    series = [(11, "7.4", "2026-11-10T21:00:00Z", "2026-11-10"), (12, "7.4", "2026-11-10T22:00:00Z", "2026-11-10"),
              (13, "7.4", "2026-11-10T23:00:00Z", "2026-11-10")]
    fix_cases["upmerge: a failure the next day within 24 h of a series belongs to it"] = (
        day_class(series + [(20, "7.3", "2026-11-11T22:00:00Z", "2026-11-11")]), "real")
    fix_cases["upmerge: a failure the next day beyond 24 h of a series belongs to it too"] = (
        day_class(series + [(20, "7.3", "2026-11-11T23:30:00Z", "2026-11-11")]), "real")
    fix_cases["series: two failed jobs of one run with the same name do not cut it"] = (
        (day_class(series), day_class(series, twins=(12,)), day_class(series[:2], twins=(11, 12))), ("real", "real", "unknown"))
    rec_runs = [(1, "7.4", "2026-11-10T23:00:00Z", "2026-11-10"), (3, "7.4", None, "2026-11-12")]
    fix_cases["recurrence: 2 days apart, a run known by its date only, with or without cache/runs"] = (
        (day_class(rec_runs), day_class(rec_runs, {3: "2026-11-12T00:30:00Z"}),
         day_class(rec_runs, {3: "2026-11-12T23:30:00Z"})), ("flaky", "flaky", "flaky"))
    fix_cases["recurrence: the next day is not 2 days"] = (
        day_class([(1, "7.4", "2026-11-10T00:30:00Z", "2026-11-10"), (3, "7.4", "2026-11-11T23:30:00Z", "2026-11-11")]),
        "unknown")
    cases = dict(cases, fix_check_date=None)
    st.done = len(cases)
    bad = {k: got for k, (got, exp) in fix_cases.items() if got != exp}
    if bad:
        failed.append("fix_check_date")
        print(f"FAIL fix_check_date: {bad}", file=sys.stderr)
    cases = dict(cases, mass_failure=None)
    st.done = len(cases)
    bad = {k: got[0] for k, (got, exp) in mass_cases.items() if got[0] != exp}
    if bad:
        failed.append("mass_failure")
        print(f"FAIL mass_failure: {bad}", file=sys.stderr)
    cases = dict(cases, recurrence_branches=None)
    st.done = len(cases)
    bad = {k: got[0] for k, (got, exp) in rec_cases.items() if got[0] != exp}
    if bad:
        failed.append("recurrence_branches")
        print(f"FAIL recurrence_branches: {bad}", file=sys.stderr)
    # rebuild-check on a small fixture: identical, then one occurrence that exists only in out/backlog.json
    import tempfile
    with tempfile.TemporaryDirectory() as fx:
        def rec(job, key, excerpt):
            return {"run_id": job // 10, "job_id": job, "job": "Unit (8.4)", "branch": "7.4", "workflow": "unit-tests.yml",
                    "event": "push", "sha": f"sha{job // 10}", "date": "2026-11-0" + str(job % 9 + 1), "key": key,
                    "kind": "test", "section": "failure", "excerpt": excerpt, "component": "src/X"}
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "Idle timeout reached"), rec(21, "A::t", "Idle timeout reached"), rec(31, "B::t", "boom")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        ns = argparse.Namespace(dir=fx, repo=None)
        cmd_parse(ns)
        cmd_classify(ns)
        bl = jload(os.path.join(fx, "out", "backlog.json"))
        same = rebuild_diff(fx)
        bid = next(i for i in bl if i.startswith("B::t#"))
        bl[bid]["occurrences"].append(dict(bl[bid]["occurrences"][0], job_id=41, run_id=4))
        jdump(os.path.join(fx, "out", "backlog.json"), bl)
        diff = rebuild_diff(fx)
        # parse carry-over, from failures.jsonl only: job 51 has an attributed record, so its UNATTRIBUTED one goes;
        # cached job 71 now parses as UNATTRIBUTED only (tail log), so its old attributed record stays;
        # job 61 keeps its UNATTRIBUTED record although backlog.json names a test for it (backlog.json is not read)
        un = dict(rec(51, "UNATTRIBUTED Unit (8.4)", "x"), kind="unattributed")
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(51, "C::t", "boom"), un, dict(un, job_id=61, run_id=6), rec(71, "D::t", "boom")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "backlog.json"), {"E::t#x": {"key": "E::t", "occurrences": [{"job_id": 61}]}})
        jdump(os.path.join(fx, "cache", "jobs", "71.json"), {"id": 71, "run_id": 7, "name": "Unit (8.4)"})
        os.makedirs(os.path.join(fx, "cache", "logs"))
        with open(os.path.join(fx, "cache", "logs", "71.log"), "w", encoding="utf-8") as f:
            f.write("tail only\n")
        cmd_parse(ns)
        carried = sorted((r["job_id"], r["key"]) for r in load_failures(ns))
    # rebuild-check --from-cache: a rule that stops matching leaves failures.jsonl as it is (parse keeps the old
    # records), so only the strict parse shows it. Job 11 is not cached and job 91 is a truncated log: both keep
    # their record. Run 999 and job 82 of run 8 are in runs.jsonl with no record and no log.
    with tempfile.TemporaryDirectory() as fx:
        apply_parser_config({"parsers": ["phpunit", "failed_step", "infra"],
                             "failed_step": {"rules": [["npm install -g some-cli", "", "infra", ""]]}})
        ns = argparse.Namespace(dir=fx, repo=None)
        jdump(os.path.join(fx, "scan.json"), {})
        with open(os.path.join(here, "selftest", "failed-step-infra.log"), encoding="utf-8") as f:
            save_job(ns, 8, 81, "Unit (8.4)", f.read())
        save_job(ns, 9, 91, "Unit (8.4)", "tail only\n", original_lines=500)
        for rid in (8, 9):
            jdump(os.path.join(fx, "cache", "runs", f"{rid}.json"),
                  {"id": rid, "workflow": "unit-tests.yml", "branch": "7.4", "event": "push", "sha": f"sha{rid}",
                   "created_at": "2026-11-02T00:00:00Z", "conclusion": "failure"})
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "boom"), rec(91, "D::t", "boom")):
                f.write(json.dumps(r) + "\n")
        cmd_parse(ns)
        cmd_classify(ns)
        fc_same = rebuild_diff(fx, from_cache=True)
        rows = [dict(r, failed_job_ids=r["failed_job_ids"] + [82] * (r["run_id"] == 8)) for r in load_ledger(ns).values()]
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            for r in rows + [{"run_id": 999, "failed_job_ids": [9990], "parsed_job_ids": [9990]}]:
                f.write(json.dumps(r) + "\n")
        cmd_parse(ns)
        cmd_classify(ns)
        fc_row = rebuild_diff(fx, from_cache=True)
        apply_parser_config({})  # the rule is gone
        fc_plain = rebuild_diff(fx)
        fc_lost = rebuild_diff(fx, from_cache=True)
        # parse --strict applies the retraction to both files, and still keeps jobs 11 and 91
        cmd_parse(argparse.Namespace(dir=fx, repo=None, strict=True))
        cmd_classify(ns)
        strict_recs = sorted((r["job_id"], r["key"]) for r in load_failures(ns))
        strict_left = rebuild_diff(fx, from_cache=True)
    strict_want = [(11, "A::t"), (81, "UNATTRIBUTED Unit (8.4)"), (91, "D::t")]
    cases = dict(cases, parse_strict=None)
    st.done = len(cases)
    if strict_recs != strict_want or strict_left:
        failed.append("parse_strict")
        print(f"FAIL parse_strict: expected {strict_want} and nothing left, got {strict_recs} and {strict_left}",
              file=sys.stderr)
    fc_want = ["failures.jsonl committed only: job 81 INFRA npm install -g some-cli#",
               "failures.jsonl rebuilt only: job 81 UNATTRIBUTED Unit (8.4)#"]
    cases = dict(cases, rebuild_check_from_cache=None)
    st.done = len(cases)
    fc_rows = ["runs.jsonl committed only: run 8", "runs.jsonl committed only: run 999", "runs.jsonl rebuilt only: run 8"]
    if (fc_same or fc_row != fc_rows or fc_plain
            or [w for w in fc_want if not any(l.startswith(w) for l in fc_lost)]
            or [l for l in fc_lost if l.startswith("failures.jsonl") and " job 81 " not in l]):
        failed.append("rebuild_check_from_cache")
        print(f"FAIL rebuild_check_from_cache: identical {fc_same}, stale row {fc_row}, rule gone without the cache "
              f"{fc_plain}, rule gone from the cache {fc_lost}", file=sys.stderr)
    # failures.jsonl: a line per distinct failure and a line per job give back the records parse was given
    lay = {}
    with tempfile.TemporaryDirectory() as fx:
        ns = argparse.Namespace(dir=fx, repo=None)
        path = os.path.join(fx, "failures.jsonl")
        jdump(os.path.join(fx, "scan.json"), {})

        def put(lines, mode="w"):
            with open(path, mode, encoding="utf-8") as f:
                f.writelines(json.dumps(o) + "\n" for o in lines)

        def stops(fn):
            try:
                fn(ns)
            except SystemExit:
                return True
            return False

        def dumped(recs):
            return sorted(json.dumps(r, sort_keys=True) for r in recs)
        given = [rec(11, "A::t", "boom"), rec(21, "A::t", "boom"), dict(rec(31, "A::t", "boom"), component="src/Y"),
                 rec(11, "B::t", "bang")]
        put(given)
        cmd_parse(ns)
        with open(path, encoding="utf-8") as f:
            written = [json.loads(l) for l in f]
        lay["the records come back, run fields included"] = dumped(load_failures(ns)) == dumped(
            dict(r, sig=sig_of("test", r["excerpt"])) for r in given)
        lay["a line per distinct failure, then a line per job, no run field"] = (
            [o.get("jobs") for o in written] == [[11, 21], [31], [11], None, None, None]
            and [o["job_id"] for o in written[3:]] == [11, 21, 31] and not any(k in o for o in written for k in RUN_FIELDS))
        import contextlib
        import io
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            cmd_seen(argparse.Namespace(dir=fx, run=None, job=None, excerpt=None, key="^A::t$", occurrences=2))
        lay["seen --occurrences lists the latest ones"] = [l for l in shown.getvalue().splitlines() if l[:2] == "  "] == [
            "  2026-11-04 7.4 sha2 run 2 job 21 Unit (8.4)", "  2026-11-05 7.4 sha3 run 3 job 31 Unit (8.4)"]
        put([dict(written[0], jobs=[11, 31])], "a")  # the other side of a merge: same failure, another job
        cmd_parse(ns)
        with open(path, encoding="utf-8") as f:
            lay["the lines of both sides of a merge are joined"] = json.loads(f.readline())["jobs"] == [11, 21, 31]
        put([dict(rec(11, "A::t", "boom"), branch="?", date="")])
        cmd_parse(ns)
        lay["a record with unknown run fields takes those of runs.jsonl"] = [
            (r["branch"], r["date"]) for r in load_failures(ns)] == [("7.4", "2026-11-03")]
        put([dict(rec(11, "A::t", "boom"), branch="8.0")])
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, encoding="utf-8") as f:
            lay["a record that contradicts runs.jsonl stops the write"] = stops(cmd_parse) and f.read() == text
        put([dict(written[0], jobs=[11, 51])])
        lay["a job with no job line stops the load"] = stops(load_failures)
        put([written[0], written[3], {"job_id": 21, "run_id": 9, "job": "Unit (8.4)"}])
        lay["a job of a run that runs.jsonl lacks stops the load"] = stops(load_failures)
    cases = dict(cases, failures_layout=None)
    st.done = len(cases)
    if not all(lay.values()):
        failed.append("failures_layout")
        print(f"FAIL failures_layout: {[k for k, v in lay.items() if not v]}", file=sys.stderr)
    # manual.json: annotate -> manual.json -> classify without out/
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "boom"), rec(21, "B::t", "boom")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        ns = argparse.Namespace(dir=fx, repo=None)
        cmd_parse(ns)
        cmd_annotate(argparse.Namespace(dir=fx, match="^A::t#", status="triaged", owner=None, override=None, notes="n1",
                                        append_notes="n2", board="fix-1", fixed_by=None, merged_at=None, fix_commit=None,
                                        all_sigs=False))  # out/ missing: annotate classifies first
        aid = next(i for i in jload(os.path.join(fx, "out", "backlog.json")) if i.startswith("A::t#"))
        saved = jload(os.path.join(fx, "manual.json"))
        import shutil
        shutil.rmtree(os.path.join(fx, "out"))
        cmd_classify(ns)
        a_ = jload(os.path.join(fx, "out", "backlog.json"))[aid]
        round_trip = (sorted(saved) == [aid] and a_["status"] == "triaged" and a_["board"] == "fix-1"
                      and a_["notes"].startswith("n1\n") and a_["notes"].endswith(": n2"))
        # a changed input makes out/ stale: the next reader re-classifies
        jdump(os.path.join(fx, "manual.json"), {**saved, aid: {**saved[aid], "owner": "me"}})
        ensure_out(ns)
        imported = jload(os.path.join(fx, "out", "backlog.json"))[aid]["owner"] == "me"
    # rebuild-check leaves the inputs as they are: a stale out/ is classified without saving manual.json or the STAMP
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(rec(11, "A::t", "boom")) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        ns = argparse.Namespace(dir=fx, repo=None, from_cache=False)
        cmd_parse(ns)
        cmd_classify(ns)
        aid = next(iter(jload(os.path.join(fx, "out", "backlog.json"))))
        raw = json.dumps({aid: {"status": "triaged"}}, indent=1)  # no final newline: save_manual would add one
        with open(os.path.join(fx, "manual.json"), "w", encoding="utf-8") as f:
            f.write(raw)
        cmd_rebuild_check(ns)
        with open(os.path.join(fx, "manual.json"), encoding="utf-8") as f:
            rc_kept = f.read() == raw
        with open(os.path.join(fx, "out", "STAMP"), encoding="utf-8") as f:
            rc_stale = f.read().strip() != inputs_hash(ns)
        rc_used = jload(os.path.join(fx, "out", "backlog.json"))[aid]["status"] == "triaged"
        ensure_out(ns)
        with open(os.path.join(fx, "manual.json"), encoding="utf-8") as f:
            rc_saved = f.read().endswith("\n")
    if not (rc_kept and rc_stale and rc_used and rc_saved):
        failed.append("rebuild_check_read_only")
        print(f"FAIL rebuild_check_read_only: manual.json kept {rc_kept}, STAMP left stale {rc_stale}, "
              f"manual.json read {rc_used}, next reader saves {rc_saved}", file=sys.stderr)
    cases = dict(cases, rebuild_check_read_only=None)
    st.done = len(cases)
    # candidates: candidates.json and others.json split the backlog (the board concatenates them). One fixer target
    # (A, flaky on a maintained branch); every other entry leaves by a different filter of the candidate list.
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "Idle timeout reached"), rec(21, "A::t", "Idle timeout reached"),
                      rec(31, "B::t", 'Class "X" not found'),  # class real
                      dict(rec(41, "INFRA x", "boom"), kind="infra"),
                      dict(rec(51, "UNATTRIBUTED Unit (8.4)", "x"), kind="unattributed"),
                      rec(61, "C::t", "Idle timeout reached"), rec(71, "C::t", "Idle timeout reached"),  # status fixed below
                      dict(rec(81, "D::t", "boom"), branch="chore/skip"),  # out_of_scope_branches
                      dict(rec(91, "E::t", "boom"), branch="feat/x")):  # candidate_min_branches
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {"out_of_scope_branches": ["chore/skip"], "candidate_min_branches": 2})
        ns = argparse.Namespace(dir=fx, repo=None, kb=os.path.join(fx, "KB.md"))
        cmd_parse(ns)
        cmd_classify(ns)
        ids_ = {i.split("#")[0]: i for i in jload(os.path.join(fx, "out", "backlog.json"))}
        jdump(os.path.join(fx, "manual.json"), {ids_["C::t"]: {"status": "fixed"}, ids_["A::t"]: {"status": "triaged", "cause": "dst"}})
        jdump(os.path.join(fx, "causes.json"), {"dst": {"title": "T", "mechanism": "M", "evidence": ["e1"], "fix_idea": "F",
                                                        "board": ""}})
        cmd_candidates(ns)
        split_groups = jload(os.path.join(fx, "out", "candidates", "groups.json"))
        split_cause = {r["test"]: r["cause"] for n in ("candidates.json", "others.json")
                       for r in jload(os.path.join(fx, "out", "candidates", n))}
        split_bl = set(jload(os.path.join(fx, "out", "backlog.json")))
        split_c, split_o = ([f"{r['test']}#{r['sig']}" for r in jload(os.path.join(fx, "out", "candidates", n))]
                            for n in ("candidates.json", "others.json"))
        split_g = {n: {r["test"]: "/".join(r.get("group") or ["missing"]) for r in jload(os.path.join(fx, "out", "candidates", n))}
                   for n in ("candidates.json", "others.json")}
    # candidates: every record of both files carries its board group
    want_g = {"candidates.json": {"A::t": "analyzed/"},
              "others.json": {"B::t": "others/realsig", "C::t": "others/fixed", "D::t": "todo/unknown", "E::t": "todo/unknown",
                              "INFRA x": "todo/ci", "UNATTRIBUTED Unit (8.4)": "others/unattributed"}}
    cases = dict(cases, candidates_group=None)
    st.done = len(cases)
    if split_g != want_g:
        failed.append("candidates_group")
        print(f"FAIL candidates_group: expected {want_g}, got {split_g}", file=sys.stderr)
    # groups.json beside both files: A's cause card, its prompt from fixer-prompt.md; each record carries its cause
    sg = split_groups[0] if len(split_groups) == 1 else {}
    groups_file = {
        "one card": len(split_groups) == 1 and sg.get("id") == "dst",
        "card fields": {k: sg.get(k) for k in ("board", "group", "title", "mechanism", "evidence", "fix_idea", "members",
                                                 "entries", "failures")}
                       == {"board": "", "group": ["analyzed", ""], "title": "T", "mechanism": "M", "evidence": ["e1"],
                           "fix_idea": "F", "members": [ids_["A::t"]], "entries": 1, "failures": 2},
        "prompt names the slug, a member and the Pick command": all(x in sg.get("prompt", "") for x in (
            "`dst`", ids_["A::t"], f"--dir {os.path.relpath(fx, os.path.dirname(here))} claim dst --board <id>")),
        "prompt placeholders filled": "{" not in sg.get("prompt", "{"),
        "cause field": split_cause == {"A::t": "dst", "B::t": "", "C::t": "", "D::t": "", "E::t": "", "INFRA x": "",
                                       "UNATTRIBUTED Unit (8.4)": ""},
    }
    cases = dict(cases, groups_file=None)
    st.done = len(cases)
    if not all(groups_file.values()):
        failed.append("groups_file")
        print(f"FAIL groups_file: {[k for k, v in groups_file.items() if not v]}; got {split_groups}", file=sys.stderr)
    # board_group: one entry per group and subgroup of the Candidates site, the first-match order, the field
    # defaults (case list approved by the user, 2026-12-08; next-action groups, 2026-12-10)
    def oc(date="2026-11-01", branch="main"):
        return {"run_id": 1, "job_id": 1, "branch": branch, "date": date}
    def be(status="new", board="", kind="test", cls="unknown", **kw):
        return {"key": "A::t", "status": status, "board": board, "kind": kind, "classification": cls,
                "occurrences": [oc()], **kw}
    old = [oc("2026-08-31")]
    group_cases = {
        "board": (be("triaged", "fix-1", cls="flaky"), "board/"),
        "triaged flaky with no cause": (be("triaged", cls="flaky"), "todo/nocause"),
        "not flaky by status": (be("not-flaky"), "others/ruled"),
        "not flaky by class": (be("triaged", cls="real"), "others/ruled"),
        "wontfix is ruled": (be("wontfix", cls="flaky"), "others/ruled"),
        "triaged ci entry with no card": (be("triaged", kind="infra", cls="infra"), "todo/ci"),
        "infra override on a test entry": (be(classification_override="infra"), "todo/ci"),
        "closed ci entry: not-flaky": (be("not-flaky", kind="infra", cls="infra"), "others/ruled"),
        "closed crash: wontfix": (be("wontfix", kind="fatal", cls="real"), "others/ruled"),
        "ci entry with a cause: ci card": (be("triaged", kind="infra", cls="infra", cause="dst"), "ci/"),
        "a ci card stays in ci when its cause holds a board": (be("triaged", kind="fatal", cause="pinned"), "ci/"),
        "fixed ci entry": (be("fixed", kind="infra", cls="infra", cause="dst"), "others/fixed"),
        "state leak, new": (be(classification_override="state-leak"), "todo/flakysig"),
        "state leak with a cause": (be("triaged", classification_override="state-leak", cause="dst"), "analyzed/"),
        "state leak with no cause": (be("triaged", classification_override="state-leak"), "todo/nocause"),
        "inconclusive": (be("triaged"), "triaged/inconclusive"),
        "watch failing on the cutoff day": (be("triaged", occurrences=[oc("2026-09-01")]), "triaged/inconclusive"),
        "watch expired": (be("triaged", occurrences=old), "others/expired"),
        "expiry counts in-scope failures only": (be("triaged", occurrences=old + [oc(branch="chore/skip")]), "others/expired"),
        "a watch on a board record does not expire": (be("triaged", "fix-1", occurrences=old), "board/"),
        "a reported entry does not expire": (be("reported", occurrences=old), "triaged/inconclusive"),
        "a flaky verdict does not expire": (be("triaged", cls="flaky", occurrences=old), "todo/nocause"),
        "status new does not expire": (be(occurrences=old), "todo/unknown"),
        "flaky signature": (be(cls="flaky"), "todo/flakysig"),
        "unknown": (be(), "todo/unknown"),
        "real signature": (be(cls="real"), "others/realsig"),
        "new ci entry": (be(kind="infra", cls="infra"), "todo/ci"),
        "fixed": (be("fixed", cls="flaky"), "others/fixed"),
        "regressed": (be("regressed", cls="flaky"), "regressed/again"),
        "regressed before board": (be("regressed", "fix-1", cls="flaky"), "regressed/again"),
        "regressed before cause": (be("regressed", cls="flaky", cause="dst"), "regressed/again"),
        "fixed, a branch the fix does not reach": (be("fixed", cls="flaky", fix_check={"open_branches": ["main"]}),
                                                   "regressed/open"),
        "fixed, that branch out of scope": (be("fixed", cls="flaky", fix_check={"open_branches": ["chore/skip"]}),
                                            "others/fixed"),
        "fixed real, a branch the fix does not reach": (be("fixed", cls="real", fix_check={"open_branches": ["main"]}),
                                                        "others/fixed"),
        "crash": (be(kind="fatal", key="FATAL boom"), "todo/ci"),
        "crash of class flaky": (be(kind="fatal", cls="flaky", key="FATAL boom"), "todo/ci"),
        "crash of class real": (be(kind="fatal", cls="real", key="FATAL boom"), "todo/ci"),
        "unattributed": (be(kind="unattributed"), "others/unattributed"),
        "wontfix leaves its board card": (be("wontfix", "fix-1", cls="flaky"), "others/ruled"),
        "not flaky leaves its board card": (be("not-flaky", "fix-1", cls="flaky"), "others/ruled"),
        "wontfix leaves its cause card": (be("wontfix", cls="flaky", cause="dst"), "others/ruled"),
        "a ci card keeps its wontfix entry": (be("wontfix", kind="fatal", cause="pinned"), "ci/"),
        "fixed before board": (be("fixed", "fix-1"), "others/fixed"),
        "own board before ci with no card": (be(board="fix-1", kind="fatal"), "board/"),
        "board before unattributed": (be(board="fix-1", kind="unattributed"), "board/"),
        "crash before triaged": (be("triaged", kind="fatal"), "todo/ci"),
        "unattributed before triaged": (be("triaged", kind="unattributed"), "others/unattributed"),
        "no status": ({k: v for k, v in be().items() if k != "status"}, "todo/unknown"),
        "class override": (be(classification_override="real"), "others/realsig"),
        "cause card": (be("triaged", cls="flaky", cause="dst"), "analyzed/"),
        "cause on the board": (be("triaged", cls="flaky", cause="pinned"), "board/"),
        "unknown cause slug": (be("triaged", cls="flaky", cause="gone"), "todo/nocause"),
        "fixed before cause": (be("fixed", cls="flaky", cause="dst"), "others/fixed"),
        "crash with a cause: ci card": (be("triaged", kind="fatal", cls="flaky", cause="dst"), "ci/"),
    }
    cases = dict(cases, board_group=None)
    st.done = len(cases)
    cs, gskip, gcut = {"dst": {"board": ""}, "pinned": {"board": "fix-9"}}, ("chore/skip",), "2026-09-01"
    got_g = {k: "/".join(board_group(e, cs, gskip, gcut)) for k, (e, exp) in group_cases.items()}
    bad = {k: got_g[k] for k, (e, exp) in group_cases.items() if got_g[k] != exp}
    for k, got, exp in (("a state leak is a candidate", bool(candidate_scopes(be(classification_override="state-leak"))), True),
                        ("a ci entry is no candidate", bool(candidate_scopes(be(classification_override="infra"))), False),
                        ("cause board wins", effective_board(be(board="fix-1", cause="pinned"), cs), "fix-9"),
                        ("own board when the cause has none", effective_board(be(board="fix-1", cause="dst"), cs), "fix-1"),
                        ("cutoff 90 days before until", watch_cutoff({"until": "2026-12-10"}), "2026-09-11"),
                        ("no until, no expiry", watch_cutoff({}), "")):
        if got != exp:
            bad[k] = got
    # One rule: Others holds no fixer target (candidate_scopes), the open groups hold the fixed ones a fix misses.
    bad.update({f"candidate in {got_g[k]}: {k}": "candidate" for k, (e, exp) in group_cases.items()
                if got_g[k].startswith("others/") and candidate_scopes(e, gskip, gcut)})
    bad.update({f"no candidate in {got_g[k]}: {k}": "none" for k, (e, exp) in group_cases.items()
                if got_g[k] == "regressed/open" and not candidate_scopes(e, gskip, gcut)})
    if bad:
        failed.append("board_group")
        print(f"FAIL board_group: {bad}", file=sys.stderr)
    cases = dict(cases, candidates_split=None)
    st.done = len(cases)
    if (len(split_bl) != 7 or [i.split("#")[0] for i in split_c] != ["A::t"] or len(split_o) != len(set(split_o))
            or set(split_c) & set(split_o) or set(split_c) | set(split_o) != split_bl):
        failed.append("candidates_split")
        print(f"FAIL candidates_split: backlog {sorted(split_bl)}, candidates.json {split_c}, others.json {sorted(split_o)}",
              file=sys.stderr)
    # annotate --cause and the cause command (refusals leave manual.json and causes.json as they were)
    def refused(fn, ns_):
        try:
            fn(ns_)
        except SystemExit:
            return True
        return False
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "boom"), rec(21, "B::t", "boom"), rec(31, "C::t", "boom"), rec(41, "D::t", "boom"),
                      dict(rec(51, "FATAL x", "boom"), kind="fatal")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        jdump(os.path.join(fx, "causes.json"), {"dst": {"board": ""}, "pinned": {"board": "fix-9"}})
        cmd_parse(argparse.Namespace(dir=fx, repo=None))

        def an(match, **kw):
            return argparse.Namespace(**{**dict(dir=fx, match=match, status=None, owner=None, override=None, notes=None,
                                                append_notes=None, board=None, fixed_by=None, merged_at=None,
                                                fix_commit=None, all_sigs=False, cause=None), **kw})
        def man(key):
            return next((v for k, v in (jload(os.path.join(fx, "manual.json"), {}) or {}).items() if k.startswith(key)), {})
        cmd_annotate(an("^A::t#", status="triaged", override="flaky", cause="dst"))
        annotate_cause = {"sets the cause with the verdict": man("A::t#").get("cause") == "dst"}
        for k, ns_ in (("refuses status new", an("^B::t#", override="flaky", cause="dst")),
                       ("refuses a class other than flaky", an("^B::t#", status="triaged", cause="dst")),
                       ("refuses status not-flaky", an("^B::t#", status="not-flaky", override="flaky", cause="dst")),
                       ("refuses an unknown slug", an("^A::t#", cause="gone")),
                       ("refuses a board other than the cause's", an("^C::t#", status="triaged", override="flaky",
                                                                       board="fix-1", cause="pinned"))):
            annotate_cause[k] = refused(cmd_annotate, ns_) and man(k == "refuses an unknown slug" and "A::t#" or "B::t#"
                                                                   if "board" not in k else "C::t#").get("cause", "") == (
                "dst" if k == "refuses an unknown slug" else "")
        annotate_cause["'' refused on a flaky verdict with no board"] = (refused(cmd_annotate, an("^A::t#", cause=""))
                                                                          and man("A::t#").get("cause") == "dst")
        cmd_annotate(an("^A::t#", cause="", board="fix-3"))
        annotate_cause["'' removes it, a board record kept"] = "cause" not in man("A::t#") and man("A::t#").get("board") == "fix-3"
        # a verdict leaves a next action (flaky: a card; not-flaky: class real); a notes edit is no verdict
        verdict = {
            "refuses a flaky verdict with no cause": refused(cmd_annotate, an("^B::t#", status="triaged", override="flaky"))
                                                     and man("B::t#").get("status", "new") == "new",
            "refuses triaged with class real": refused(cmd_annotate, an("^B::t#", status="triaged", override="real"))
                                               and man("B::t#").get("status", "new") == "new"}
        cmd_annotate(an("^C::t#", status="triaged", override="flaky", board="fix-4"))
        verdict["a flaky verdict on a board record needs no cause"] = man("C::t#").get("status") == "triaged"
        bl_ = jload(os.path.join(fx, "out", "backlog.json"))
        bid = next(k for k in bl_ if k.startswith("B::t#"))
        bl_[bid].update(status="triaged", classification_override="flaky")  # a verdict older than the rule
        jdump(os.path.join(fx, "out", "backlog.json"), bl_)
        cmd_annotate(an("^B::t#", append_notes="seen again"))
        verdict["a notes edit on an older flaky verdict with no cause passes"] = "seen again" in man("B::t#").get("notes", "")
        cmd_annotate(an("^B::t#", status="not-flaky"))
        verdict["not-flaky sets class real"] = (man("B::t#").get("status"), man("B::t#").get("classification_override")) \
                                               == ("not-flaky", "real")
        cmd_annotate(an("^C::t#", status="not-flaky", override="infra"))
        verdict["--override wins over not-flaky's class real"] = man("C::t#").get("classification_override") == "infra"

        def cz(slug, **kw):
            return argparse.Namespace(**{**dict(dir=fx, slug=slug, title=None, mechanism=None, evidence=None,
                                                fix_idea=None, board=None, ticket=None, actionable=None, by=None,
                                                why=None), **kw})
        def cause_of(slug):
            return (jload(os.path.join(fx, "causes.json"), {}) or {}).get(slug)
        cause_cmd = {k: refused(cmd_cause, ns_) and cause_of(ns_.slug) is None for k, ns_ in (
            ("refuses an uppercase slug", cz("Dst-x", title="T", mechanism="M")),
            ("refuses a slug over 40 characters", cz("a" * 41, title="T", mechanism="M")),
            ("refuses a slug shaped like a board id", cz("fix-12", title="T", mechanism="M")),
            ("refuses a slug shaped like a suffixed board id", cz("fix-02-sqlcommon", title="T", mechanism="M")),
            ("a new slug needs a title and a mechanism", cz("new-one", title="T")))}
        cmd_cause(cz("new-one", title=" T ", mechanism="M", evidence=["e1", " ", "e2"], fix_idea="F"))
        no_verdict = {f: "" for f in ACTIONABLE_FIELDS}
        cause_cmd["creates every field"] = cause_of("new-one") == {"title": "T", "mechanism": "M", "evidence": ["e1", "e2"], "confidence": "",
                                                                   "fix_idea": "F", "board": "", "ticket": "", "lead": "", **no_verdict}
        cmd_cause(cz("new-one", fix_idea="G", board="ux-03"))
        cause_cmd["an edit keeps the other fields"] = cause_of("new-one") == {
            "title": "T", "mechanism": "M", "evidence": ["e1", "e2"], "fix_idea": "G", "board": "ux-03", "ticket": "", "lead": "",
            "confidence": "", **no_verdict}
        cmd_cause(cz("new-one", ticket=" T-7 "))
        cause_cmd["sets the ticket"] = cause_of("new-one")["ticket"] == "T-7" and cause_of("new-one")["board"] == "ux-03"
        cmd_cause(cz("new-one", ticket=""))
        cause_cmd["ticket '' removes it"] = cause_of("new-one")["ticket"] == ""
        cause_cmd["refuses a board another cause holds"] = (refused(cmd_cause, cz("new-one", board="fix-9"))
                                                            and cause_of("new-one")["board"] == "ux-03")
        cause_cmd["refuses a malformed board id"] = (refused(cmd_cause, cz("new-one", board="12"))
                                                     and cause_of("new-one")["board"] == "ux-03")
        cmd_cause(cz("new-one", board="fix-02-sqlcommon"))
        cause_cmd["accepts a suffixed board id"] = cause_of("new-one")["board"] == "fix-02-sqlcommon"
        cmd_cause(cz("new-one", board=""))
        cause_cmd["board '' removes it"] = cause_of("new-one")["board"] == ""
        # CI cards: a CI entry (class infra, override included, or kind fatal) joins a cause with status triaged; a
        # cause holds CI, flaky or state-leak entries only; the actionable verdict is for CI cards only
        for slug in ("env-x", "env-y", "leak-x"):
            cmd_cause(cz(slug, title="T", mechanism="M"))
        annotate_ci = {
            "refuses a CI entry not triaged": refused(cmd_annotate, an("^FATAL x#", cause="env-x"))
                                              and "cause" not in man("FATAL x#"),
            "refuses a triaged CI entry with no cause": refused(cmd_annotate, an("^FATAL x#", status="triaged"))
                                                        and man("FATAL x#").get("status", "new") == "new"}
        cmd_annotate(an("^FATAL x#", status="triaged", cause="env-x"))
        annotate_ci["a crash joins with status triaged in the same call"] = man("FATAL x#").get("cause") == "env-x"
        cmd_annotate(an("^C::t#", status="triaged", cause="env-x"))
        annotate_ci["an infra override on a test entry joins"] = man("C::t#").get("cause") == "env-x"
        annotate_ci["refuses an override alone that mixes the cause"] = (
            refused(cmd_annotate, an("^C::t#", override="flaky"))
            and man("C::t#").get("classification_override") == "infra")
        cmd_annotate(an("^A::t#", cause="dst"))
        annotate_ci["refuses a flaky entry in a CI cause"] = (refused(cmd_annotate, an("^A::t#", cause="env-x"))
                                                              and man("A::t#").get("cause") == "dst")
        annotate_ci["refuses a CI entry in a flaky cause"] = (
            refused(cmd_annotate, an("^D::t#", status="triaged", override="infra", cause="dst"))
            and "cause" not in man("D::t#"))
        annotate_ci["refuses a state leak in a flaky cause"] = (
            refused(cmd_annotate, an("^D::t#", status="triaged", override="state-leak", cause="dst"))
            and "cause" not in man("D::t#"))
        annotate_ci["refuses a triaged state leak with no cause"] = (
            refused(cmd_annotate, an("^D::t#", status="triaged", override="state-leak"))
            and man("D::t#").get("status", "new") == "new")
        cmd_annotate(an("^D::t#", status="triaged", override="state-leak", cause="leak-x"))
        annotate_ci["a state leak joins its own cause"] = man("D::t#").get("cause") == "leak-x"
        annotate_ci["refuses a flaky entry in a state-leak cause"] = (refused(cmd_annotate, an("^A::t#", cause="leak-x"))
                                                                      and man("A::t#").get("cause") == "dst")
        cmd_annotate(an("^D::t#", status="not-flaky"))
        annotate_ci["not-flaky on a state leak sets class real"] = man("D::t#").get("classification_override") == "real"
        actionable = {k: refused(cmd_cause, ns_) and cause_of(ns_.slug).get("actionable", "") == "" for k, ns_ in (
            ("refuses a flaky cause", cz("dst", actionable="no", by="me", why="w")),
            ("refuses yes without --why", cz("env-x", actionable="yes", by="me")),
            ("refuses no without --by", cz("env-x", actionable="no", why="w")),
            ("refuses --by without a verdict", cz("env-x", by="me")),
            ("refuses --why with the clear", cz("env-x", actionable="", why="w")))}
        import datetime as dt
        cmd_cause(cz("env-x", actionable="no", by=" me ", why=" runner image "))
        actionable["sets the four fields, the date by the command"] = {f: cause_of("env-x")[f] for f in ACTIONABLE_FIELDS} == {
            "actionable": "no", "actionable_by": "me", "actionable_why": "runner image",
            "actionable_on": dt.datetime.now(dt.timezone.utc).date().isoformat()}
        cmd_cause(cz("env-x", title="T2"))
        actionable["an edit keeps the verdict"] = cause_of("env-x")["actionable"] == "no"
        cmd_cause(cz("env-x", actionable=""))
        actionable["'' clears the four"] = {f: cause_of("env-x")[f] for f in ACTIONABLE_FIELDS} == no_verdict
        cmd_cause(cz("env-y", actionable="yes", by="me", why="w"))
        actionable["refuses a test entry in a cause with a verdict"] = (refused(cmd_annotate, an("^A::t#", cause="env-y"))
                                                                        and man("A::t#").get("cause") == "dst")
    cases = dict(cases, annotate_cause=None, annotate_verdict=None, cause_command=None, annotate_ci=None,
                 cause_actionable=None)
    if not all(annotate_ci.values()):
        failed.append("annotate_ci")
        print(f"FAIL annotate_ci: {[k for k, v in annotate_ci.items() if not v]}", file=sys.stderr)
    if not all(actionable.values()):
        failed.append("cause_actionable")
        print(f"FAIL cause_actionable: {[k for k, v in actionable.items() if not v]}", file=sys.stderr)
    if not all(verdict.values()):
        failed.append("annotate_verdict")
        print(f"FAIL annotate_verdict: {[k for k, v in verdict.items() if not v]}", file=sys.stderr)
    if not all(annotate_cause.values()):
        failed.append("annotate_cause")
        print(f"FAIL annotate_cause: {[k for k, v in annotate_cause.items() if not v]}", file=sys.stderr)
    if not all(cause_cmd.values()):
        failed.append("cause_command")
        print(f"FAIL cause_command: {[k for k, v in cause_cmd.items() if not v]}", file=sys.stderr)
    # cause_groups: the cards of groups.json from the records of both files
    def gr(test, group, board="", cause="", occ=1, last="2026-11-01", br=("b",)):
        return {"test": test, "sig": "s", "group": group, "board": board, "cause": cause, "occurrences": occ,
                "last_seen": last, "branches": list(br)}
    gcs = {"x": {"title": "X", "mechanism": "MX", "evidence": ["ex"], "fix_idea": "FX", "board": ""},
           "y": {"title": "Y", "mechanism": "MY", "evidence": [], "fix_idea": "", "board": "ux-2"},
           "z": {"title": "Z", "mechanism": "MZ", "evidence": [], "fix_idea": "", "board": ""},
           "w": {"title": "W", "mechanism": "MW", "evidence": [], "fix_idea": "", "board": "", "ticket": "T-2"}}
    cg = cause_groups([gr("X1", ["analyzed", ""], cause="x", occ=2, last="2026-11-05", br=("b2",)),
                       gr("X2", ["analyzed", ""], cause="x", occ=3, last="2026-11-03", br=("b1", "b2")),
                       gr("X3", ["others", "fixed"], cause="x", occ=9),
                       gr("Y1", ["board", ""], board="ux-2", cause="y", occ=1, last="2026-11-09"),
                       gr("Y2", ["board", ""], board="ux-2", occ=1, last="2026-11-02"),
                       gr("H1", ["board", ""], board="fix-1", occ=2, last="2026-11-07"),
                       gr("Z1", ["others", "fixed"], cause="z", occ=4),
                       gr("W1", ["analyzed", ""], cause="w", occ=2, last="2026-11-01"),
                       gr("T1", ["triaged", "flaky"], occ=7)],
                      gcs, "{slug}|{title}|{members}|{failures}|{dir}|{nope}|{ticket}", state_dir="flaky-scan/x")
    by = {g["id"]: g for g in cg}
    cause_group = {
        "cause card sums its members": (by.get("x", {}).get("failures"), by.get("x", {}).get("entries"),
                                        by.get("x", {}).get("members")) == (5, 2, ["X1#s", "X2#s"]),
        "last seen and branches over the members": (by.get("x", {}).get("last_seen"), by.get("x", {}).get("branches"))
                                                   == ("2026-11-05", ["b1", "b2"]),
        "record with no cause: card named after it": {k: by.get("fix-1", {}).get(k) for k in ("board", "group", "title", "prompt")}
                                                     == {"board": "fix-1", "group": ["board", ""], "title": "", "prompt": ""},
        "a cause holding a board takes its record's entries": by.get("y", {}).get("members") == ["Y1#s", "Y2#s"]
                                                              and by.get("y", {}).get("group") == ["board", ""] and "ux-2" not in by,
        "fixed member left out, card with no member dropped": "z" not in by and "X3#s" not in by.get("x", {}).get("members", []),
        "triaged records make no card": all("T1#s" not in g["members"] for g in cg),
        "order: failures, then last seen": [g["id"] for g in cg] == ["x", "y", "fix-1", "w"],
        "prompt filled for a cause with no board": by.get("x", {}).get("prompt") == "x|X|- `X1#s`\n- `X2#s`|5|flaky-scan/x|{nope}|none\n",
        "card and prompt carry the cause's ticket": (by.get("w", {}).get("ticket"), by.get("x", {}).get("ticket"))
                                                    == ("T-2", "") and by.get("w", {}).get("prompt", "").endswith("|T-2\n"),
        "no prompt on the board": by.get("y", {}).get("prompt") == "",
    }
    cases = dict(cases, cause_groups=None)
    st.done = len(cases)
    if not all(cause_group.values()):
        failed.append("cause_groups")
        print(f"FAIL cause_groups: {[k for k, v in cause_group.items() if not v]}; got {cg}", file=sys.stderr)
    # pending_work: what the board's Repos tab calls pending, from the merged rows
    def pw(group, name="groups.json", failures=2, board="", d="a"):
        row = {"dir": d, "group": group, "board": board, "failures": failures}
        return pending_work({"groups.json": [], "candidates.json": [], "others.json": [], name: [row]}).get(d, 0)
    pending = {
        "a cause with no record": pw(["analyzed", ""]) == 1,
        "not one that failed once, nor one with a record": (pw(["analyzed", ""], failures=1), pw(["board", ""], board="fix-1")) == (0, 0),
        "CI causes unless parked or held": [pw(["ci", s]) for s in ("torule", "repeat", "fix", "parked")]
                                           + [pw(["ci", "torule"], board="fix-1")] == [1, 1, 1, 0, 0],
        "entries to triage": [pw(["todo", s], "candidates.json") for s in ("flakysig", "unknown", "nocause")] == [1, 1, 1],
        "of the entries with no candidate file, CI ones and verdicts without a cause only": [
            pw(["todo", s], "others.json") for s in ("flakysig", "unknown", "ci", "nocause")] == [0, 0, 1, 1],
        "failures back after a fix, with a record or not": (pw(["regressed", "again"], "candidates.json", board="fix-1"),
                                                            pw(["regressed", "open"], "candidates.json")) == (1, 0),
    }
    cases = dict(cases, pending_work=None)
    st.done = len(cases)
    if not all(pending.values()):
        failed.append("pending_work")
        print(f"FAIL pending_work: {[k for k, v in pending.items() if not v]}", file=sys.stderr)
    # CI cards and state-leak cards: a CI card's state from its cause's verdict, the order, no fixer prompt; a
    # state-leak card's prompt gets the sentence of fixer-prompt.md; classify never sets class state-leak
    def cv(v="", on=""):
        return {"title": "C", "mechanism": "M", "board": "", "actionable": v, "actionable_by": "me" if v else "",
                "actionable_why": "w" if v else "", "actionable_on": on}
    ccs = {"rule": cv(), "fix": cv("yes", "2026-11-01"), "same-day": cv("no", "2026-11-05"),
           "after": cv("no", "2026-11-04"), "boarded": dict(cv(), board="fix-7"),
           "leak": {"title": "L", "mechanism": "M", "board": ""}, "flk": {"title": "F", "mechanism": "M", "board": ""}}
    ccg = cause_groups([gr("R1", ["ci", ""], cause="rule", occ=1, last="2026-11-01"),
                        gr("F1", ["ci", ""], cause="fix", occ=9, last="2026-11-05"),
                        gr("S1", ["ci", ""], cause="same-day", occ=8, last="2026-11-05T10:00:00Z"),
                        gr("A1", ["ci", ""], cause="after", occ=2, last="2026-11-05"),
                        gr("B1", ["ci", ""], board="fix-7", cause="boarded", occ=3, last="2026-11-02"),
                        dict(gr("L1", ["analyzed", ""], cause="leak", occ=1), **{"class": "state-leak"}),
                        dict(gr("K1", ["analyzed", ""], cause="flk", occ=1), **{"class": "flaky"})],
                       ccs, *fixer_template(), state_dir="flaky-scan/x")
    cby = {g["id"]: g for g in ccg}
    leak_sentence = fixer_template()[1]["state-leak"]
    ci_cards = {
        "no verdict: torule": cby.get("rule", {}).get("group") == ["ci", "torule"],
        "yes: fix": cby.get("fix", {}).get("group") == ["ci", "fix"],
        "no, last failure the verdict's day: parked": cby.get("same-day", {}).get("group") == ["ci", "parked"],
        "no, a failure the day after: repeat": cby.get("after", {}).get("group") == ["ci", "repeat"],
        "a ci card stays in ci with its board shown": cby.get("boarded", {}).get("group") == ["ci", "torule"]
                                                      and cby.get("boarded", {}).get("board") == "fix-7",
        "torule and repeat first, then failures": [g["id"] for g in ccg if g["group"][0] == "ci"]
                                                  == ["boarded", "after", "rule", "fix", "same-day"],
        "a ci card carries the verdict": {f: cby.get("after", {}).get(f) for f in ACTIONABLE_FIELDS}
                                         == {"actionable": "no", "actionable_by": "me", "actionable_why": "w",
                                             "actionable_on": "2026-11-04"},
        "no fixer prompt on a ci card": all(g["prompt"] == "" for g in ccg if g["group"][0] == "ci"),
        "card types": [cby.get(k, {}).get("type") for k in ("rule", "leak", "flk")] == ["ci", "state-leak", "flaky"],
        "the state-leak sentence is in the template file": "state leak" in leak_sentence and "{" not in leak_sentence,
        "a state-leak prompt gets the sentence": leak_sentence in cby.get("leak", {}).get("prompt", ""),
        "a flaky prompt does not": leak_sentence not in cby.get("flk", {}).get("prompt", leak_sentence)
                                   and "{type_note}" not in cby.get("flk", {}).get("prompt", "{type_note}"),
    }
    mci = merge_across_dirs({"candidates.json": [], "others.json": [
        dict(gr("S1", ["ci", ""], cause="same-day", last=last), dir=d, repo="o/r")
        for d, last in (("symfony", "2026-11-05"), ("pr", "2026-11-06"))], "groups.json": [
        dict(cby["same-day"], dir="symfony", id="symfony/same-day"), dict(cby["same-day"], dir="pr", id="pr/same-day",
                                                                          last_seen="2026-11-06")]},
                            ["pr", "symfony"], {"symfony"})["groups.json"]
    ci_cards["merged ci card: a failure in another dir after the verdict is a repeat"] = (
        [(g["id"], g["group"]) for g in mci] == [("symfony/same-day", ["ci", "repeat"])])
    leftover = classify("A::t", "test", [dict(mo("s1", 1, (0, 0)), excerpt="Failed asserting that two arrays are identical")])
    ci_cards["classify files leftover state as flaky, never state-leak"] = leftover == ("flaky", "ordering / leftover state")
    cases = dict(cases, ci_cards=None)
    st.done = len(cases)
    if not all(ci_cards.values()):
        failed.append("ci_cards")
        print(f"FAIL ci_cards: {[k for k, v in ci_cards.items() if not v]}; got {ccg}", file=sys.stderr)
    # board_merge: two state dirs merged; others/realsig apart; a dir with no out/candidates files is refused
    with tempfile.TemporaryDirectory() as fx:
        for name, repo, nreal in (("one", "a/one", 2), ("two", "b/two", 0)):
            os.makedirs(os.path.join(fx, name, "out", "candidates"))
            real = [{"repo": repo, "test": f"{name}::r{i}", "sig": "s", "group": ["others", "realsig"]} for i in range(nreal)]
            for n, recs in (("candidates.json", [{"repo": repo, "test": f"{name}::t", "sig": "s", "file": "f.md",
                                                  "cause": "c", "branches": ["b"]}]),
                            ("others.json", [{"repo": repo, "test": f"{name}::u", "sig": "s", "group": ["others", "cisig"]},
                                             *real, {"repo": repo, "test": f"{name}::v", "sig": "s"}]),
                            ("groups.json", [{"id": "fix-1", "members": [f"{name}::t#s"], "branches": ["b"]}])):
                write_records(os.path.join(fx, name, "out", "candidates", n), recs)
        bm, bm_real = board_merge([os.path.join(fx, "one"), os.path.join(fx, "two")])
        # counted: A::t is in both directories of o/r, its message with other numbers; o/q fails with it too
        def rb(test, excerpt, n, day, repo="o/r"):
            return {"repo": repo, "test": test, "sig": "s", "group": ["others", "realsig"], "occurrences": n, "last_seen": day,
                    "status": "new", "board": "", "branches": [f"b{n}"], "jobs": [{"excerpt": excerpt, "date": day, "url": f"u{n}"}, {"url": "old"}]}
        for name, recs in (("push", [rb("A::t", "no ext 8.3", 2, "2026-01-01"), rb("B::t", "no ext 8.4", 5, "2026-01-02"), rb("C::t", "", 1, "2026-01-03")]),
                           ("prs", [rb("A::t", "no ext 8.6", 4, "2026-01-04")]), ("q", [rb("Z::t", "no ext 9.1", 1, "2026-01-05", "o/q")])):
            os.makedirs(os.path.join(fx, name, "out", "candidates"))
            for n in BOARD_FILES:
                write_records(os.path.join(fx, name, "out", "candidates", n), recs if n == "others.json" else [])
        mm_real = board_merge([os.path.join(fx, n) for n in ("push", "prs", "q")])[1]
        os.makedirs(os.path.join(fx, "three"))
        try:
            board_merge([os.path.join(fx, "three")])
            bm_missing = ""
        except SystemExit as ex:
            bm_missing = str(ex)
    bm_rows = {n: [board_row(r) for r in bm[n]] for n in BOARD_FILES}
    board_files = {
        "counts are the sums": [len(bm[n]) for n in BOARD_FILES] == [2, 4, 2],
        "every record names its dir": [r["dir"] for r in bm["others.json"]] == ["one", "one", "two", "two"],
        "records keep their repo": [r["repo"] for r in bm["candidates.json"]] == ["a/one", "b/two"],
        "card ids get the dir": [g["id"] for g in bm["groups.json"]] == ["one/fix-1", "two/fix-1"],
        "unread fields dropped": not any(k in r for rows in bm_rows.values() for r in rows for k in BOARD_DROPPED),
        "branches kept as their count": [r.get("branch_count") for n in ("candidates.json", "groups.json", "others.json")
                                         for r in bm_rows[n]] == [1, 1, 1, 1, None, None, None, None],
        "real bug records apart": len(bm_real) == 2 and not any(
            r.get("group") == ["others", "realsig"] for r in bm["others.json"]),
        "real bug records counted per repo": counted(bm_real)["by_repo"] == [
            {"repo": "a/one", "dirs": ["one"], "messages": 1, "entries": 2}],
        "copies of one test in two directories are one, a message of two repositories counts once": counted(
            mm_real) == {"entries": 4, "messages": 2, "by_repo": [
                {"repo": "o/q", "dirs": ["q"], "messages": 1, "entries": 1},
                {"repo": "o/r", "dirs": ["prs", "push"], "messages": 2, "entries": 3}]},
        "missing files name the dir and the all command": "three" in bm_missing and " all`" in bm_missing,
    }
    cases = dict(cases, board_files=None)
    st.done = len(cases)
    if not all(board_files.values()):
        failed.append("board_files")
        print(f"FAIL board_files: {[k for k, v in board_files.items() if not v]}", file=sys.stderr)
    # inherit_decisions_from: an entry with no decision of its own takes the sibling's (never saved here); an own
    # decision wins; annotate on an inherited field makes the decision its own; rebuild-check sees the sibling
    with tempfile.TemporaryDirectory() as fx:
        src, dst = os.path.join(fx, "src"), os.path.join(fx, "dst")
        for d, recs_ in ((src, (rec(11, "A::t", "boom"), rec(21, "B::t", "boom"))),
                         (dst, (rec(31, "A::t", "boom"), rec(41, "B::t", "boom"), rec(51, "C::t", "boom")))):
            os.makedirs(d)
            with open(os.path.join(d, "failures.jsonl"), "w", encoding="utf-8") as f:
                f.write("".join(json.dumps(r) + "\n" for r in recs_))
        jdump(os.path.join(src, "scan.json"), {})
        jdump(os.path.join(dst, "scan.json"), {"inherit_decisions_from": "src"})
        jdump(os.path.join(src, "causes.json"), {"c1": {"title": "T", "mechanism": "M", "evidence": [], "fix_idea": "", "board": ""}})
        for d in (src, dst):
            cmd_parse(argparse.Namespace(dir=d, repo=None))
        sid = lambda d, k: next(i for i in jload(os.path.join(d, "out", "backlog.json")) if i.startswith(k))
        mk = lambda d, k: argparse.Namespace(dir=d, match="^" + re.escape(sid(d, k)) + "$", status=None, owner=None,
                                             override=None, notes=None, append_notes=None, board=None, fixed_by=None,
                                             merged_at=None, fix_commit=None, all_sigs=False, cause=None)
        cmd_classify(argparse.Namespace(dir=src, repo=None))
        cmd_classify(argparse.Namespace(dir=dst, repo=None))
        cmd_annotate(argparse.Namespace(**{**vars(mk(src, "A::t#")), "status": "triaged", "override": "flaky", "cause": "c1"}))
        cmd_annotate(argparse.Namespace(**{**vars(mk(src, "B::t#")), "status": "wontfix", "owner": "me"}))
        cmd_annotate(argparse.Namespace(**{**vars(mk(dst, "B::t#")), "status": "not-flaky", "override": "real"}))
        cmd_classify(argparse.Namespace(dir=dst, repo=None))
        bl = jload(os.path.join(dst, "out", "backlog.json"))
        ea, eb, ec = (bl[sid(dst, k)] for k in ("A::t#", "B::t#", "C::t#"))
        stale = False
        with open(os.path.join(dst, "out", "STAMP"), encoding="utf-8") as f:
            stamp = f.read().strip()
        cmd_annotate(argparse.Namespace(**{**vars(mk(src, "A::t#")), "append_notes": "seen"}))
        stale = stamp != inputs_hash(argparse.Namespace(dir=dst))
        cmd_classify(argparse.Namespace(dir=dst, repo=None))
        cmd_candidates(argparse.Namespace(dir=dst, repo=None, kb=None))
        cand = {r["test"]: r for r in jload(os.path.join(dst, "out", "candidates", "candidates.json"))
                + jload(os.path.join(dst, "out", "candidates", "others.json"))}
        rebuild_same = rebuild_diff(dst) == []
        not_saved = sid(dst, "A::t#") not in (jload(os.path.join(dst, "manual.json"), {}) or {})
        cmd_annotate(argparse.Namespace(**{**vars(mk(dst, "A::t#")), "status": "fix-proposed"}))
        own = (jload(os.path.join(dst, "manual.json"), {}) or {}).get(sid(dst, "A::t#"), {})
    inherit = {
        "no decision here: the sibling's is taken": (ea["status"], ea["classification_override"], ea["cause"], ea.get("inherited_from"))
                                                    == ("triaged", "flaky", "c1", "src"),
        "an own decision wins": (eb["status"], eb["classification_override"], eb.get("inherited_from")) == ("not-flaky", "real", None),
        "no sibling decision: nothing taken": (ec["status"], ec.get("inherited_from")) == ("new", None),
        "inherited fields are not saved here": not_saved,
        "the sibling's manual.json is in the stamp": stale,
        "the sibling's cause keeps its card group": cand.get("A::t", {}).get("group") == ["analyzed", ""]
                                                    and cand.get("A::t", {}).get("inherited") == "src",
        "rebuild-check reads the sibling": rebuild_same,
        "annotate on an inherited field makes them all own": (own.get("status"), own.get("classification_override"), own.get("cause"))
                                                             == ("fix-proposed", "flaky", "c1"),
    }
    cases = dict(cases, inherit_decisions=None)
    st.done = len(cases)
    if not all(inherit.values()):
        failed.append("inherit_decisions")
        print(f"FAIL inherit_decisions: {[k for k, v in inherit.items() if not v]}", file=sys.stderr)
    # merge_across_dirs: one record per repo + test + sig, primary from the directory others inherit from; cards of
    # one board record merged, failures recounted from the merged records
    def mr(d, test, group, occ, last, first=None, jobs=0, repo="o/r", board=""):
        r = {"dir": d, "repo": repo, "test": test, "sig": "s", "group": group, "occurrences": occ, "last_seen": last,
             "branches": [d + "-b"], "board": board, "jobs": [{"date": f"2026-11-0{i + 1}", "url": f"{d}{i}"} for i in range(jobs)]}
        return dict(r, first_seen=first) if first else r
    mg = merge_across_dirs({
        "candidates.json": [mr("pr", "T1", ["todo", "flakysig"], 3, "2026-11-04", jobs=3),
                            mr("pr", "T2", ["triaged", "flaky"], 1, "2026-11-02", jobs=1),
                            mr("x", "T1", ["todo", "flakysig"], 1, "2026-11-01", repo="other/r", jobs=1)],
        "others.json": [mr("symfony", "T1", ["triaged", "flaky"], 2, "2026-11-03", first="2026-10-01", jobs=2),
                        mr("symfony", "T3", ["board", ""], 5, "2026-11-05", jobs=4, board="fix-1"),
                        mr("pr", "T3", ["board", ""], 4, "2026-11-06", jobs=1, board="fix-1"),
                        mr("symfony", "T4", ["analyzed", ""], 1, "2026-12-23", first="2026-12-23", jobs=1),
                        mr("pr", "T4", ["others", "fixed"], 5, "2026-10-02", first="2026-09-01", jobs=3),
                        mr("symfony", "T5", ["others", "fixed"], 1, "2026-10-01", jobs=1),
                        mr("pr", "T5", ["others", "fixed"], 2, "2026-10-02", jobs=1)],
        "groups.json": [{"dir": "pr", "id": "pr/fix-1", "board": "fix-1", "members": ["T3#s"], "failures": 4, "last_seen": "2026-11-06", "branches": ["pr-b"]},
                        {"dir": "symfony", "id": "symfony/fix-1", "board": "fix-1", "members": ["T3#s"], "failures": 5, "last_seen": "2026-11-05", "branches": ["symfony-b"]},
                        {"dir": "symfony", "id": "symfony/c4", "board": "", "members": ["T4#s"], "failures": 1, "last_seen": "2026-12-23", "branches": ["symfony-b"]}],
    }, ["pr", "symfony", "x"], {"symfony"})
    t1 = [r for n in ("candidates.json", "others.json") for r in mg[n] if r["test"] == "T1" and r["repo"] == "o/r"]
    t4, t5 = ([r for r in mg["others.json"] if r["test"] == t] for t in ("T4", "T5"))
    merge = {
        "a fixed copy of an open record does not count": [(r["dirs"], r["occurrences"], r["first_seen"], r["branches"], len(r["jobs"])) for r in t4]
                                                         == [(["symfony", "pr"], 1, "2026-12-23", ["symfony-b"], 1)],
        "fixed copies of a fixed record count": [r["occurrences"] for r in t5] == [3],
        "one record per signature and repo": len(t1) == 1 and sum(r["test"] == "T1" for r in mg["candidates.json"] + mg["others.json"]) == 2,
        "primary from the inherited-from dir, in its file": t1 and t1[0]["dir"] == "symfony" and t1[0] in mg["others.json"]
                                                           and t1[0]["group"] == ["triaged", "flaky"],
        "dirs, occurrences, dates and branches over the copies": t1 and (t1[0]["dirs"], t1[0]["occurrences"], t1[0]["last_seen"],
                                                                          t1[0]["first_seen"], t1[0]["branches"])
                                                                 == (["symfony", "pr"], 5, "2026-11-04", "2026-10-01", ["pr-b", "symfony-b"]),
        "others keep the 3 latest jobs": t1 and [j["url"] for j in t1[0]["jobs"]] == ["pr2", "symfony1", "pr1"],
        "a signature in one dir is left as it is": [r for r in mg["candidates.json"] if r["test"] == "T2"][0].get("dirs") is None,
        "cards of one board record merged, failures recounted": [(g["id"], g["failures"], g.get("dirs")) for g in mg["groups.json"]]
                                                                == [("symfony/fix-1", 9, ["symfony", "pr"]), ("symfony/c4", 1, None)],
    }
    cases = dict(cases, merge_across_dirs=None)
    st.done = len(cases)
    if not all(merge.values()):
        failed.append("merge_across_dirs")
        print(f"FAIL merge_across_dirs: {[k for k, v in merge.items() if not v]}; got {mg}", file=sys.stderr)
    # kb_patterns: table rows carry their line number (the candidate brief links the row, it no longer pastes it);
    # KNOWLEDGE.md keeps them in section 6, PATTERNS.md in section 1, which may end the file
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "KB.md"), "w", encoding="utf-8") as f:
            f.write("# KB\n## 6. Patterns\n| Signature | a | b |\n|---|---|---|\n| `Idle timeout reached for x` | y | z |\n## 7. Log\n")
        with open(os.path.join(fx, "P.md"), "w", encoding="utf-8") as f:
            f.write("# P\n## 1. Patterns\n| Signature | a | b |\n|---|---|---|\n| `cannot extend final class` | y | z |\n")
        kb_rows = kb_patterns(os.path.join(fx, "KB.md")) + kb_patterns(os.path.join(fx, "P.md"), "1")
        # pattern_rows: an analysis's rows are found in section 6 of KNOWLEDGE.md, in targets/<stack>/PATTERNS.md, or in both
        own = lambda kb_: [(pattern_label(f_, kb_), r_[3]) for f_, r_ in pattern_rows(kb_)
                           if f_ != os.path.abspath(default_patterns())]
        kb_old, kb_new = os.path.join(fx, "KB.md"), os.path.join(fx, "new", "KNOWLEDGE.md")
        os.makedirs(os.path.join(fx, "new", "targets", "acme"))
        with open(kb_new, "w", encoding="utf-8") as f:
            f.write("# KB\nno pattern table here\n")
        with open(os.path.join(fx, "new", "targets", "acme", "PATTERNS.md"), "w", encoding="utf-8") as f:
            f.write("# acme\n## 1. Patterns\n| Signature | a | b |\n|---|---|---|\n| `Malformed URL here` | y | z |\n")
        layouts = {"section 6": own(kb_old), "targets": own(kb_new)}
        with open(kb_new, "a", encoding="utf-8") as f:
            f.write("## 6. Patterns\n| Signature | a | b |\n|---|---|---|\n| `Idle timeout reached for x` | y | z |\n")
        layouts["both"] = own(kb_new)
        method_rows = len(pattern_rows(kb_old)) - 1
    if [(r[3], r[4]) for r in kb_rows] != [(["Idle timeout reached for x"], 5), (["cannot extend final class"], 5)]:
        failed.append("kb_patterns")
        print(f"FAIL kb_patterns: got {kb_rows}", file=sys.stderr)
    s6, acme = ("KB.md", ["Idle timeout reached for x"]), ("targets/acme/PATTERNS.md", ["Malformed URL here"])
    if layouts != {"section 6": [s6], "targets": [acme], "both": [("KNOWLEDGE.md", s6[1]), acme]} or method_rows < 1:
        failed.append("pattern_rows")
        print(f"FAIL pattern_rows: got {layouts}, {method_rows} method rows", file=sys.stderr)
    # the method's own table: 3 cells a row, no file name as a signature, and an escaped pipe that splits no cell
    own_rows = kb_patterns(default_patterns(), "1")
    with open(default_patterns(), encoding="utf-8") as f:
        table = f.read().split("\n## 1. ", 1)[1].split("\n## ", 1)[0]
    wide = [ln[:60] for ln in table.splitlines() if ln.startswith("|") and len(re.findall(r"(?<!\\)\|", ln)) != 4]
    files_ = [f_ for r in own_rows for f_ in r[3] if f_.endswith(".md")]
    clock = next((r for r in own_rows if "createFromFormat()" in r[0]), ("", ""))
    if wide or files_ or not clock[0].endswith("`|`)") or not clock[1].startswith("a second boundary"):
        failed.append("method_patterns")
        print(f"FAIL method_patterns: not 3 cells {wide}, file names {files_}, clock row {clock[:2]}", file=sys.stderr)
    # note_named: the whole record id, never the number of another stack's record
    named = [note_named(ln, b) for ln, b in (("# fix-02: A::t", "fix-02"), ("# lw-02: A::t", "lw-02"), ("# fix #40: A::t", "fix-40"),
                                             ("# A repro (DST, fix-25)", "fix-25"), ("# lw-02: A::t", "fix-02"), ("# fix-02: A::t", "lw-02"),
                                             ("# fix-02-sqlcommon: A::t", "fix-02"), ("# fix #400: A::t", "fix-40"), ("# A::t", ""))]
    if named != [True] * 4 + [False] * 5:
        failed.append("note_named")
        print(f"FAIL note_named: got {named}", file=sys.stderr)
    cases = dict(cases, manual_json=None, untracked_derived=None, kb_patterns=None, pattern_rows=None, method_patterns=None,
                 note_named=None)
    st.done = len(cases)
    r = subprocess.run(["git", "-C", here, "ls-files"], capture_output=True, text=True)
    tracked = [f for f in r.stdout.splitlines() if re.search(r"(^|/)(out/|backlog\.json$|BACKLOG\.md$|candidates/)", f)]
    if tracked:
        failed.append("untracked_derived")
        print(f"FAIL untracked_derived: git tracks derived files, e.g. {tracked[:3]}", file=sys.stderr)
    if not (round_trip and imported):
        failed.append("manual_json")
        print(f"FAIL manual_json: round trip {round_trip}, stale out/ re-classified {imported}", file=sys.stderr)
    apply_parser_config({})
    want = [(51, "C::t"), (61, "UNATTRIBUTED Unit (8.4)"), (71, "D::t")]
    cases = dict(cases, rebuild_check=None, parse_carry_over=None)
    st.done = len(cases)
    if carried != want:
        failed.append("parse_carry_over")
        print(f"FAIL parse_carry_over: expected {want}, got {carried}", file=sys.stderr)
    if same or diff != [bid]:
        failed.append("rebuild_check")
        print(f"FAIL rebuild_check: expected [] and [{bid}], got {same} and {diff}", file=sys.stderr)
    # candidate_fnames: unique names stay as they are; shared ones get the class, then a hash
    it = [(k, {"key": k.split("#")[0], "sig": k.split("#")[1]}, "", [], k.split("#")[0].split("::")[-1])
          for k in ("Symfony\\Component\\X\\Tests\\ATest::testOne#s1", "Symfony\\Component\\X\\Tests\\ATest::testTwo#s1",
                    "Symfony\\Component\\X\\Tests\\BTest::testTwo#s1", "Symfony\\Component\\X\\Tests\\Sub\\BTest::testTwo#s1")]
    names, shared = candidate_fnames(it)
    exp = ["X--testOne--s1.md", "X--ATest--testTwo--s1.md"]
    got = [names[(k, "")] for k, *_ in it]
    cases = dict(cases, candidate_fnames=None)
    st.done = len(cases)
    if got[:2] != exp or len(set(got)) != 4 or not got[2].startswith("X--BTest--testTwo--s1--") or len(shared) != 3:
        failed.append("candidate_fnames")
        print(f"FAIL candidate_fnames: got {got}, shared {sorted(shared)}", file=sys.stderr)
    # single_branch_noise: class+sig group on 1 branch without re-run pass is noise; 2 branches, re-run or annotation keep it
    def it_(eid, key, sig, br, rid=1, **kw):
        return (eid, {"key": key, "sig": sig, **kw}, "", [{"branch": b, "run_id": rid} for b in br], key.split("::")[-1])
    its = [it_("a", "N\\ATest::t1", "s", ["x:p"]), it_("b", "N\\ATest::t2", "s", ["x:p"]),
           it_("c", "N\\BTest::t1", "s", ["x:p"]), it_("d", "N\\BTest::t2", "s", ["y:q"]),
           it_("e", "N\\CTest::t1", "s", ["x:p"], rid=9), it_("f", "N\\DTest::t1", "s", ["x:p"], owner="me"),
           it_("g", "FATAL boom", "s", ["x:p"]), it_("h", "N\\ETest::t1", "s", ["3.x"])]
    got = sorted(k[0] for k in single_branch_noise(its, {9}, 2, re.compile(DEFAULT_MAINTAINED)))
    cases = dict(cases, single_branch_noise=None)
    st.done = len(cases)
    if got != ["a", "b", "g"] or single_branch_noise(its, {9}, 0):
        failed.append("single_branch_noise")
        print(f"FAIL single_branch_noise: expected ['a', 'b', 'g'], got {got}", file=sys.stderr)
    # link: pace from the API headers (Pacer), one query per term, repo-level cache over the old per-dir ones,
    # links_searched, entries with no candidate file skipped
    clock = [1000.0]

    def fake_sleep(d):
        clock[0] += d

    def pacer_gap(floor, headers):
        pc = Pacer(floor, clock=lambda: clock[0], sleep=fake_sleep)
        pc.update(headers)
        return round(pc.next_at - clock[0], 2)
    rl = {"x-ratelimit-remaining": str(SEARCH_RESERVE), "x-ratelimit-reset": str(clock[0] + 60)}
    pace = {
        "fresh window: no wait": pacer_gap(None, dict(rl, **{"x-ratelimit-remaining": "29"})) == 0,
        "at the reserve: spread over the window": pacer_gap(SEARCH_FLOOR, rl) == round(60 / SEARCH_RESERVE, 2),
        "near the reset: the floor": pacer_gap(SEARCH_FLOOR, dict(rl, **{"x-ratelimit-reset": str(clock[0] + 6)})) == SEARCH_FLOOR,
        "--sleep is a floor at all times": [pacer_gap(6.0, dict(rl, **{"x-ratelimit-remaining": n})) for n in ("29", "11")] == [6.0, 6.0],
        "few calls left: spread over the window": pacer_gap(SEARCH_FLOOR, dict(rl, **{"x-ratelimit-remaining": "5"})) == 12.0,
        "none left: wait for the reset": pacer_gap(SEARCH_FLOOR, dict(rl, **{"x-ratelimit-remaining": "0"})) == 61.0,
        "no headers: the floor": pacer_gap(SEARCH_FLOOR, {}) == SEARCH_FLOOR,
    }
    real_gh, real_search, real_pacer = gh, gh_search, Pacer
    globals()["gh"] = lambda *a, **k: ('HTTP/2.0 200 OK\r\nX-Ratelimit-Remaining: 7\r\nX-Ratelimit-Reset: 99\r\n\r\n'
                                       '{"items": [{"number": 5, "title": "t", "state": "open", "created_at": "2026-01-02T00:00:00Z",'
                                       ' "pull_request": {"url": "u"}}, {"number": 4, "title": "i", "state": "closed",'
                                       ' "created_at": "2026-01-01T00:00:00Z"}]}')
    try:
        parsed = gh_search("repo:o/r x")
    finally:
        globals()["gh"] = real_gh
    pace["gh -i output: items and headers"] = (parsed[0][0]["pr"], parsed[0][1]["pr"], parsed[1]["x-ratelimit-remaining"]) == (True, False, "7")
    calls = []

    def fake_search(q, per_page=20):
        calls.append(q)
        found = {"testNoise": [{"number": 31, "title": "Fix testNoise", "state": "closed", "created_at": "2026-11-01T0", "pr": True}]}
        return found.get(q.rsplit(" ", 1)[-1], []), {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(clock[0] + 30)}
    with tempfile.TemporaryDirectory() as root:
        fx, sib, oth = (os.path.join(root, n) for n in ("x", "sib", "oth"))

        def lrec(job, key, branch):
            return {"run_id": job, "job_id": job, "job": "Unit", "branch": branch, "workflow": "unit-tests.yml",
                    "event": "push", "sha": f"sha{job}", "date": "2026-11-02", "key": key, "kind": "test",
                    "section": "failure", "excerpt": "boom", "component": "src/X"}
        os.makedirs(fx)
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (lrec(1, "N\\ATest::testOld", "7.4"), lrec(2, "N\\BTest::testShared", "8.0"), lrec(3, "N\\CTest::testNew", "7.4"),
                      lrec(4, "N\\DTest::testNoise", "x:p"), lrec(5, "N\\ETest::testDone", "7.4"),
                      lrec(6, "N\\FTest::testMore", "7.4"), lrec(7, "N\\GTest::testNew", "8.0"),
                      lrec(8, "N\\HTest::testMore", "7.4")):
                f.write(json.dumps(r) + "\n")
        done_id = "N\\ETest::testDone#" + sig_of("test", "boom")
        leak_id = "N\\HTest::testMore#" + sig_of("test", "boom")
        jdump(os.path.join(fx, "scan.json"), {"repo": "o/r", "candidate_min_branches": 2})
        jdump(os.path.join(fx, "manual.json"), {done_id: {"links_searched": "2026-12-01"},
                                                leak_id: {"classification_override": "state-leak"}})
        jdump(os.path.join(sib, "scan.json"), {"repo": "o/r"})
        jdump(os.path.join(oth, "scan.json"), {"repo": "o/z"})
        it_ = {"number": 11, "title": "old issue", "state": "open", "created_at": "2026-10-01T0", "pr": False}
        jdump(search_cache_file(os.path.join(fx, "cache", "search"), "repo:o/r is:issue testOld"), [it_])
        jdump(search_cache_file(os.path.join(fx, "cache", "search"), "repo:o/r is:pull-request testOld"),
              [dict(it_, number=12, pr=True)])
        jdump(search_cache_file(os.path.join(sib, "cache", "search"), "repo:o/r testShared"), [dict(it_, number=21)])
        jdump(search_cache_file(os.path.join(oth, "cache", "search"), "repo:o/r testNew"), [dict(it_, number=41)])
        ns = argparse.Namespace(dir=fx, repo=None, classes=list(LINK_CLASSES), refresh=False, quick=True, match=None,
                                sleep=None, all_entries=False, dry_run=False)
        globals().update(gh_search=fake_search, Pacer=lambda floor: real_pacer(floor, clock=lambda: clock[0], sleep=fake_sleep))
        global REPO
        repo0, REPO = REPO, "o/r"
        try:
            cmd_classify(ns)
            t0 = clock[0]
            cmd_link(ns)
            run1, waited = list(calls), clock[0] - t0
            bl = jload(os.path.join(fx, "out", "backlog.json"))
            lk = {e["key"].split("::")[1]: ([l["number"] for l in e["links"]], e.get("links_searched")) for e in bl.values()}
            leak_searched = bl[leak_id].get("links_searched")
            run1_shared = sorted(os.listdir(os.path.join(root, ".cache", "search", "o_r")))
            cmd_link(argparse.Namespace(**{**vars(ns), "all_entries": True}))
            run2 = calls[len(run1):]
            cmd_link(ns)
            run3 = calls[len(run1) + len(run2):]
            calls_before_dry = len(calls)
            cmd_link(argparse.Namespace(**{**vars(ns), "refresh": True, "match": "testNew", "dry_run": True}))
            dry = calls[calls_before_dry:]
            cmd_link(argparse.Namespace(**{**vars(ns), "refresh": True, "match": "testNew"}))
            run4 = calls[calls_before_dry:]
            man = jload(os.path.join(fx, "manual.json"))
        finally:
            globals().update(gh_search=real_search, Pacer=real_pacer)
            REPO = repo0
    today = time.strftime("%Y-%m-%d", time.gmtime())
    link = {
        "one query per term, no is: qualifier": run1 == ["repo:o/r testNew", "repo:o/r testMore"],
        "a state-leak entry is searched by default": leak_searched == today,
        "old two-query cache read (issue + PR)": lk.get("testOld") == ([12, 11], today),
        "old cache of a sibling dir of the same repo read": lk.get("testShared") == ([21], today),
        "another repo's dir not read": lk.get("testNew") == ([], today),
        "searches and old caches land in the repo cache": run1_shared == ["repo_o_r_testMore.json", "repo_o_r_testNew.json",
                                                                         "repo_o_r_testOld.json", "repo_o_r_testShared.json"],
        "no candidate file: skipped unless --all-entries": "testNoise" not in [q[-9:] for q in run1] and run2 == ["repo:o/r testNoise"],
        "paced from the headers (0 left: waits for the reset)": 30 < waited < 40,
        "links_searched: a 0-link entry is not searched again": run3 == [] and lk.get("testDone") == ([], "2026-12-01"),
        "links_searched saved in manual.json": sum("links_searched" in m for m in man.values()) == 8,
        "--refresh searches again past the cache, a term shared by two entries once": run4 == ["repo:o/r testNew"],
        "--refresh --dry-run searches nothing": dry == [],
        "a data set holding :: is not searched, nor splits the key": search_terms(
            {"key": "A\\FooTest::testX@Bar::BAZ (#3)"}) == ["testX", "FooTest"]
        and search_terms({"key": "A\\FooTest::testX@set"}) == ["testX", "FooTest"],
        "a message key: its Class::method, else no crash on `@` or `::`": [search_terms({"key": k}) for k in (
            "FATAL Declaration of A\\Mock@anonymous::query(string $sql", "PHPUNIT-ERROR FooTest::testX",
            "PHPUNIT-ERROR ?::testX", "CI-ERROR undefined method It<int, A\\B>::current().",
            "CI-ERROR user@host: ::error:: no test")] == [
                ["query", "Mock"], ["testX", "FooTest"], ["testX"], ["current", "B"], []],
    }
    urls = {"https://h.example/log?sig=secret": "h.example", "http://[::1?sig=secret": "?", "http://[::1]:80/x": "::1"}
    cases = dict(cases, scrub=None)
    st.done = len(cases)
    if {u: scrub(f"a {u} b") for u in urls} != {u: f"a {h} b" for u, h in urls.items()}:
        failed.append("scrub")
        print(f"FAIL scrub: {[scrub(u) for u in urls]}", file=sys.stderr)
    cases = dict(cases, link_pacing=None, link_search=None)
    st.done = len(cases)
    if not all(pace.values()):
        failed.append("link_pacing")
        print(f"FAIL link_pacing: {[k for k, v in pace.items() if not v]}", file=sys.stderr)
    if not all(link.values()):
        failed.append("link_search")
        print(f"FAIL link_search: {[k for k, v in link.items() if not v]}; calls {calls}, links {lk}", file=sys.stderr)
    # collect: logs fetched --jobs at a time, written in run then job order, save_run last per run; an interrupted
    # collect keeps the runs it finished and resumes after them
    import threading
    lock, busy, order = threading.Lock(), [0, 0], []

    class Boom(Exception):
        pass

    def fake_gh(*argv, raw=False, fail=()):
        path = next(a for a in argv if a.startswith(("repos/", "rate_limit")))
        if "/actions/workflows/" in path:
            return listing_answer(*argv, runs=[{"id": i, "head_branch": "7.4", "event": "push", "created_at": "2026-11-02T00:00:00Z", "conclusion": "failure",
                                                "run_attempt": None} for i in (103, 101, 102)])  # no attempt known: no log zip
        if path.endswith("/logs"):
            jid = int(path.split("/")[-2])
            with lock:
                busy[0] += 1
                busy[1] = max(busy[1], busy[0])
            time.sleep(0.03)
            with lock:
                busy[0] -= 1
            if jid in fail:
                raise Boom() if jid == 1021 else RuntimeError("410 Gone")
            return f"log {jid}\n"
        if "/jobs" in path:
            rid = int(path.split("/runs/")[1].split("/")[0])
            order.append(("list", rid))
            return "\n".join(json.dumps({"id": rid * 10 + k, "name": f"j{k}", "conclusion": "success" if k == 3 else "failure"})
                             for k in (1, 2, 3))
        return "{}"
    real_save_job, real_save_run = save_job, save_run
    globals().update(save_job=lambda a, rid, jid, *x, **k: (order.append(("job", jid)), real_save_job(a, rid, jid, *x, **k)),
                     save_run=lambda a, r: (order.append(("run", r["id"])), real_save_run(a, r)))
    col = {}
    try:
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            cn = argparse.Namespace(dir=fx, since="2026-11-01", until="2026-11-02", workflows=["u.yml"], events=["push"],
                                    branches=[], refresh=False, force=False, all_runs=False, reruns=False, jobs=4, skip_branches=[])
            globals()["gh"] = lambda *a, **k: fake_gh(*a, **k, fail=(1022,))
            cmd_collect(cn)
            got = [x for x in order if x[0] != "list"]
            col["written in run, then job order; save_run last"] = got == [
                ("job", 1011), ("job", 1012), ("run", 101), ("job", 1021), ("run", 102), ("job", 1031), ("job", 1032), ("run", 103)]
            col["--jobs 4: logs fetched in parallel"] = busy[1] > 1
            col["a failed log is skipped, its run saved"] = os.path.exists(os.path.join(fx, "cache", "runs", "102.json"))
            col["collect marks its logs full"] = (jload(os.path.join(fx, "cache", "jobs", "1011.json")) or {}).get("full") is True
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            del order[:]
            busy[1] = 0
            globals()["gh"] = lambda *a, **k: fake_gh(*a, **k, fail=(1021,))
            try:
                cmd_collect(argparse.Namespace(**{**vars(cn), "dir": fx, "jobs": 1}))
            except Boom:
                pass
            col["--jobs 1: one call at a time"] = busy[1] == 1
            col["interrupted: finished runs kept, the rest not"] = sorted(glob.glob(os.path.join(fx, "cache", "runs", "*"))) == [
                os.path.join(fx, "cache", "runs", "101.json")]
            del order[:]
            globals()["gh"] = lambda *a, **k: fake_gh(*a, **k)
            cmd_collect(argparse.Namespace(**{**vars(cn), "dir": fx}))
            col["resumed after the finished runs"] = [x for x in order if x[0] != "job"] == [
                ("list", 102), ("list", 103), ("run", 102), ("run", 103)]
    finally:
        globals().update(gh=real_gh, save_job=real_save_job, save_run=real_save_run)
    cases = dict(cases, collect_parallel=None)
    st.done = len(cases)
    if not all(col.values()):
        failed.append("collect_parallel")
        print(f"FAIL collect_parallel: {[k for k, v in col.items() if not v]}; order {order}", file=sys.stderr)
    # collect with GraphQL job lists and log zips: one zip call per run attempt with 2+ failed logs, a job not found once
    # in the zip fetched alone, a failed zip -> job by job, a GhRetryable log -> run not saved; logs as gh would give them
    import io
    import zipfile

    def mkzip(files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n, c in files.items():
                z.writestr(n, c)
        return b.getvalue()

    calls = []

    def fake_gh_zip(*argv, raw=False):
        if argv[0] == "graphql":
            ids = [a.split("=", 1)[1] for a in argv if a.startswith("ids[]=")]
            calls.append(("graphql", tuple(ids)))
            return json.dumps({"data": {"nodes": [
                {"databaseId": 201, "checkSuite": {"checkRuns": {"pageInfo": {"hasNextPage": False}, "nodes": [
                    {"databaseId": 2011, "name": "T 1/2"}, {"databaseId": 2012, "name": "T 2/2"},
                    {"databaseId": 2013, "name": "Other"}]}}},
                {"databaseId": 202, "checkSuite": {"checkRuns": {"pageInfo": {"hasNextPage": True}, "nodes": []}}}]}})
        path = next(a for a in argv if a.startswith("repos/"))
        calls.append(path.split("/actions/", 1)[1])
        if "/actions/workflows/" in path:
            return listing_answer(*argv, runs=[{"id": i, "head_branch": "7.4", "event": "push", "created_at": "2026-11-02T00:00:00Z", "conclusion": "failure",
                                                "run_attempt": a, **({"node_id": f"N{i}"} if n else {})} for i, a, n in ((201, 1, True), (202, 2, True), (203, 1, False))])
        if path.endswith("/attempts/1/logs") and "/runs/201/" in path:
            return mkzip({"0_T 1_2.txt": b"a\r\nb\rc\n", "T 1_2/system.txt": b"x", "1_T 2_2.txt": b"t2\n",
                          "2_Other.txt": b"o", "3_Other.txt": b"o"})
        if path.endswith("/attempts/2/logs"):
            raise GhRetryable("quota")
        if path.endswith("/attempts/1/logs"):
            return b"not a zip"
        if path.endswith("/logs"):
            jid = int(path.split("/")[-2])
            if jid == 2022:
                raise GhRetryable("rate limit")
            return f"log {jid}\n"
        if "/jobs" in path:
            rid = int(path.split("/runs/")[1].split("/")[0])
            return "\n".join(json.dumps({"id": rid * 10 + k, "name": f"j{k}", "conclusion": "failure"}) for k in (1, 2))
        return "{}"
    zc = {}
    try:
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            globals()["gh"] = fake_gh_zip
            cmd_collect(argparse.Namespace(**{**vars(cn), "dir": fx}))
            lg = lambda j: gzip.open(os.path.join(fx, "cache", "logs", f"{j}.log.gz"), "rb").read().decode()  # no newline translation
            zc["one GraphQL query for the runs with a node_id"] = [c for c in calls if c[0] == "graphql"] == [
                ("graphql", ("N201", "N202"))]
            zc["jobs listed over REST only for the rest"] = sorted(c for c in calls if isinstance(c, str) and "/jobs?" in c) == [
                "runs/202/jobs?filter=latest&per_page=100", "runs/203/jobs?filter=latest&per_page=100"]
            zc["one zip call per run attempt"] = sorted(c for c in calls if isinstance(c, str) and c.startswith("runs/") and
                                                        c.endswith("/logs")) == ["runs/201/attempts/1/logs",
                                                                                "runs/202/attempts/2/logs",
                                                                                "runs/203/attempts/1/logs"]
            zc["jobs fetched alone: ambiguous in the zip, failed zips"] = sorted(
                c for c in calls if isinstance(c, str) and c.startswith("jobs/")) == [
                "jobs/2013/logs", "jobs/2021/logs", "jobs/2022/logs", "jobs/2031/logs", "jobs/2032/logs"]
            zc["zip log stored as gh text gives it"] = lg(2011) == "a\nb\nc\n" and lg(2012) == "t2\n"
            zc["fallback log stored"] = lg(2013) == "log 2013\n" and lg(2031) == "log 2031\n"
            zc["GhRetryable log: run not saved, the rest is"] = sorted(
                os.path.basename(x) for x in glob.glob(os.path.join(fx, "cache", "runs", "*"))) == ["201.json", "203.json"]
            zc["progress says retry later"] = "202: 1 logs, 1 errors, retry later" in open(
                os.path.join(fx, "cache", "collect-progress.log")).read()
    finally:
        globals()["gh"] = real_gh
    zc.update(selftest_list_runs())
    zc.update(selftest_grouped())
    # gh(): a primary rate limit waits for the reset, 5xx retried then GhRetryable, 404 permanent
    real_run, real_sleep, real_flag = subprocess.run, time.sleep, _GH_ESCAPE_FLAG
    slept, answers, left = [], [], [0]

    def fake_run(cmd, **k):
        if cmd[:3] == ["gh", "api", "rate_limit"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"remaining": left[0], "reset": int(time.time()) + answers[0]}), "")
        code, err = answers[1].pop(0)
        return subprocess.CompletedProcess(cmd, code, "ok" if not code else "", err)
    try:
        globals()["_GH_ESCAPE_FLAG"] = []
        subprocess.run, time.sleep = fake_run, lambda s: slept.append(s)
        answers[:] = [100, [(1, "gh: API rate limit exceeded for user ID 1. (HTTP 403)"), (0, "")]]
        zc["primary limit: waits for the reset, then succeeds"] = real_gh("repos/o/r") == "ok" and 100 <= slept[-1] <= 106
        left[0] = 3990
        answers[:] = [1100, [(1, "gh: API rate limit exceeded for user ID 1. (HTTP 403)")] * 2 + [(0, "")]]
        zc["refused with calls left: a minute, then two, not the reset"] = real_gh("repos/o/r") == "ok" and slept[-2:] == [60, 120]
        left[0] = 0
        answers[:] = [GH_MAX_WAIT + 100, [(1, "gh: API rate limit exceeded (HTTP 403)")]]
        try:
            real_gh("repos/o/r")
            zc["reset too far: GhRetryable"] = False
        except GhRetryable:
            zc["reset too far: GhRetryable"] = True
        answers[:] = [0, [(1, "gh: HTTP 502")] * 6]
        try:
            real_gh("repos/o/r")
            zc["5xx: GhRetryable after the retries"] = False
        except GhRetryable:
            zc["5xx: GhRetryable after the retries"] = True
        answers[:] = [0, [(1, "gh: Not Found (HTTP 404)")]]
        try:
            real_gh("repos/o/r")
            zc["404: permanent RuntimeError"] = False
        except GhRetryable:
            zc["404: permanent RuntimeError"] = False
        except RuntimeError:
            zc["404: permanent RuntimeError"] = True
    finally:
        subprocess.run, time.sleep = real_run, real_sleep
        globals()["_GH_ESCAPE_FLAG"] = real_flag
    cases = dict(cases, collect_zip=None)
    st.done = len(cases)
    if not all(zc.values()):
        failed.append("collect_zip")
        print(f"FAIL collect_zip: {[k for k, v in zc.items() if not v]}; calls {calls}", file=sys.stderr)
    # resolve --full-logs --parallel: same resolve.json, RESOLVE.md and cache as a sequential run; logs saved in job order
    saved, busy[:], netcalls = [], [0, 0], []

    def fake_gh_resolve(*argv, raw=False):
        path = argv[-1]
        netcalls.append(path)
        if path.endswith("/annotations"):
            return "[]"
        jid = int(path.split("/")[-2])
        with lock:
            busy[0] += 1
            busy[1] = max(busy[1], busy[0])
            first = gate["calls"] < 4
            gate["calls"] += 1
        if gate["barrier"] and first:
            gate["barrier"].wait()  # the first 4 downloads of the parallel run are in flight together: peak 4
        time.sleep(0.03 if jid % 2 else 0.01)  # odd jobs finish last
        with lock:
            busy[0] -= 1
        if jid == 703:
            raise RuntimeError("410 Gone")
        return f"There was 1 failure:\n\n1) Foo\\BarTest::test{jid}\nboom {jid}\n"
    res, peaks, gate = {}, {}, {"barrier": None, "calls": 0}
    globals().update(gh=fake_gh_resolve,
                     save_job=lambda a, rid, jid, *x, **k: (saved.append(jid), real_save_job(a, rid, jid, *x, **k)))
    try:
        for n in (1, 4):
            with tempfile.TemporaryDirectory() as fx:
                jdump(os.path.join(fx, "scan.json"), {})
                with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
                    for jid in range(706, 700, -1):
                        f.write(json.dumps({"run_id": 70, "job_id": jid, "job": f"j{jid}", "branch": "7.4", "workflow": "u.yml",
                                            "kind": "unattributed", "key": f"UNATTRIBUTED j{jid}", "excerpt": ""}) + "\n")
                del saved[:]
                busy[1] = 0
                rn = argparse.Namespace(dir=fx, jobs=None, log_urls=None, no_gh=False, full_logs=True,
                                        skip_branches=[], parallel=n, refetch=False)
                gate.update(barrier=threading.Barrier(4, timeout=5) if n == 4 else None, calls=0)
                cmd_resolve(rn)
                gate["barrier"] = None
                res[n] = (jload(os.path.join(fx, "resolve.json")), open(os.path.join(fx, "RESOLVE.md"), encoding="utf-8").read(),
                          {os.path.relpath(x, fx): open(x, "rb").read() if x.endswith(".json") else read_log(argparse.Namespace(dir=fx), int(os.path.basename(x).split(".")[0]))
                           for x in sorted(glob.glob(os.path.join(fx, "cache", "*", "*")))}, list(saved))
                peaks[n] = busy[1]
                if n == 4:  # again: the full logs stored by the first run are reused, unless --refetch
                    first, metas = jload(os.path.join(fx, "resolve.json")), {}
                    del netcalls[:]
                    cmd_resolve(rn)
                    again = (list(netcalls), jload(os.path.join(fx, "resolve.json")))
                    meta = os.path.join(fx, "cache", "jobs", "702.json")
                    jdump(meta, {k: v for k, v in jload(meta).items() if k != "full"})  # a meta written before the marker
                    del netcalls[:]
                    cmd_resolve(rn)
                    legacy = (list(netcalls), jload(meta).get("full"), jload(os.path.join(fx, "resolve.json")))
                    del netcalls[:]
                    cmd_resolve(argparse.Namespace(**{**vars(rn), "refetch": True}))
                    refetch = (len([c for c in netcalls if c.endswith("/logs")]), jload(os.path.join(fx, "resolve.json")))
    finally:
        globals().update(gh=real_gh, save_job=real_save_job)
    rsv = {
        "same resolve.json, RESOLVE.md and cache as sequential": res[1][:3] == res[4][:3] and len(res[1][2]) == 16,
        "logs saved in job order": res[4][3] == [701, 702, 704, 705, 706],
        "--parallel 4: in parallel, 1: one at a time": peaks == {1: 1, 4: 4},
        "a failed download is a row, not an abort": [r["source"] for r in res[4][0]] == ["full log"] * 2 + ["none"] + ["full log"] * 3,
        "second run: full logs reused, no log call, same resolve.json": [c.split("/")[-2] for c in again[0] if c.endswith("/logs")]
                                                                       == ["703"] and again[1] == first,
        "a meta without the full marker: downloaded once, then marked": sorted(c.split("/")[-2] for c in legacy[0] if c.endswith("/logs"))
            == ["702", "703"] and legacy[1] is True and legacy[2] == first,
        "--refetch downloads them all again": refetch == (6, first),
    }
    cases = dict(cases, resolve_parallel=None)
    st.done = len(cases)
    if not all(rsv.values()):
        failed.append("resolve_parallel")
        print(f"FAIL resolve_parallel: {[k for k, v in rsv.items() if not v]}; saved {res[4][3]}, peaks {peaks}", file=sys.stderr)
    # collect: PR base lookups (pulls?head=) --jobs at a time, one per label; same bases and cache/prs/ as sequential
    def fake_gh_pulls(*argv, raw=False):
        if argv[0] == "graphql":  # refused: every label goes over REST
            raise RuntimeError("HTTP 403")
        label = next(a for a in argv if a.startswith("head="))[5:]
        with lock:
            netcalls.append(label)
            busy[0] += 1
            busy[1] = max(busy[1], busy[0])
        if label == "a:x0":
            a_in.set()
        if label == "c:x2":
            a_in.wait(5)  # a:x0 is in flight, so the peak is at least 2
        else:
            c_done.wait(5)  # the others wait for c:x2, submitted third, to finish first
        with lock:
            busy[0] -= 1
            finished.append(label)
        if label == "c:x2":
            c_done.set()
            raise RuntimeError("404 Not Found")
        return "\n".join(json.dumps({"number": n, "base": f"{n}.4", "created_at": f"2026-11-0{n}T00:00:00Z"})
                         for n in (3, 1, 2) if label != "c:x1" or n == 1)
    prb, finished, a_in, c_done = {}, [], threading.Event(), threading.Event()
    globals()["gh"] = fake_gh_pulls
    try:
        mk = [{"event": "pull_request", "head_branch": f"x{k % 5}", "head_repository": {"owner": {"login": "abc"[k % 3]}},
               "created_at": f"2026-11-0{1 + k % 4}T12:00:00Z"} for k in range(30)] + [{"event": "push", "head_branch": "7.4"}]
        for n in (1, 4):
            with tempfile.TemporaryDirectory() as fx:
                del netcalls[:], finished[:]
                busy[:] = [0, 0]
                for ev in (a_in, c_done):  # sequential: nobody waits
                    (ev.set if n == 1 else ev.clear)()
                got = add_bases(argparse.Namespace(dir=fx, jobs=n), json.loads(json.dumps(mk)))
                prb[n] = ([r.get("base") for r in got], {os.path.basename(x): open(x, "rb").read()
                                                          for x in sorted(glob.glob(os.path.join(fx, "cache", "prs", "*")))},
                          sorted(netcalls), busy[1], finished[0])
        globals()["gh"] = lambda *argv, raw=False: json.dumps(
            {"number": 1, "base": "7.4" if "head=abc:fix/foo" in argv else "6.4", "created_at": "2026-11-01T00:00:00Z"})
        with tempfile.TemporaryDirectory() as fx:
            got = add_bases(argparse.Namespace(dir=fx, jobs=1), [
                {"event": "pull_request", "head_branch": b, "head_repository": {"owner": {"login": "abc"}}, "created_at": ""}
                for b in ("fix/foo", "fix_foo")])
            twins = ([r["base"] for r in got], sorted(os.listdir(os.path.join(fx, "cache", "prs"))))
        with tempfile.TemporaryDirectory() as fx:  # parallel writers of one path
            try:
                list(ordered_map(lambda k: jdump(os.path.join(fx, "same.json"), [k]), range(400), 8))
                jd = (jload(os.path.join(fx, "same.json")), os.listdir(fx))
            except OSError as e:
                jd = (None, repr(e))
        odd = {"b": [1, -2.5, 1e100, True, None, "é\n\u2028\"\\"], "a": {}, "": [], "c": ({"z": [[]], "y": {"x": ""}},), "d": {2: "k", 1: ["v"]},
               "e": [{"n": {3: {"m": [1]}}}]}
        same_text = all(json_text(x) == json.dumps(x, indent=1, sort_keys=True, ensure_ascii=False) for x in (odd, [], {}, "x", 3, None, [odd]))
    finally:
        globals()["gh"] = real_gh
    pb = {
        **selftest_graphql_prs(),
        "abc:fix/foo and abc:fix_foo: one file and one base each": twins[0] == ["7.4", "6.4"] and len(twins[1]) == 2
            and all(re.fullmatch(r"abc_fix_foo-[0-9a-f]{8}\.json", x) for x in twins[1]),
        "parallel writers of one path: no crash, one whole write kept, no temp file left": jd[1] == ["same.json"]
            and jd[0] in [[k] for k in range(400)],
        "json_text writes what json.dumps(indent=1) writes": same_text,
        "same bases and cache/prs/ as sequential": prb[1][:3] == prb[4][:3] and len(prb[1][1]) == 14,
        "one call per label": len(prb[4][2]) == len(set(prb[4][2])) == 15,
        "--jobs 4: in parallel, 1: one at a time": (prb[1][3], prb[4][3] > 1) == (1, True),
        "--jobs 4: a later label finished first": (prb[1][4], prb[4][4]) == ("a:x0", "c:x2"),
        "latest PR opened before the run; None for a failed lookup or a push": prb[1][0][:4] == ["1.4", "2.4", None, "3.4"]
            and prb[1][0][11] == "1.4" and prb[1][0][-1] is None,
    }
    cases = dict(cases, collect_pr_base=None)
    st.done = len(cases)
    if not all(pb.values()):
        failed.append("collect_pr_base")
        print(f"FAIL collect_pr_base: {[k for k, v in pb.items() if not v]}; {prb[1][0][:6]} {prb[4][2]}", file=sys.stderr)
    # parse cache key: kept across an edit outside the parser code, dropped across one inside it
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        me = f.read()
    k0 = parser_source_key(me)

    def edited(anchor_, add):
        assert me.count(anchor_) == 1, anchor_
        return parser_source_key(me.replace(anchor_, anchor_ + add))
    pk = {
        "kept: classify, report, collect edited": k0 == edited("def cmd_classify(args):\n", "    pass\n")
            == edited("def cmd_report(args):\n", "    pass\n") == edited("def pr_list(args, label):\n", "    pass\n"),
        "kept: an unrelated constant added, a comment in a parser, a call in the __main__ guard":
            k0 == parser_source_key(me + "\n\nX_UNUSED = 1\n") == edited("def clean(line):\n", "    # note\n")
            == edited('if __name__ == "__main__":\n', "    print('x')\n"),
        "dropped: a parser, a regex, a helper, the config hook edited": len({k0,
            edited("\ndef parse_phpunit(lines, comps, opts):\n", "    pass\n"), edited("\ndef parse_infra(lines, comps, opts):\n", "    pass\n"),
            edited("\nFATAL = re.compile(", "r'x|' + "), edited("def clean(line):\n", "    pass\n"),
            edited("def apply_parser_config(block):\n", "    pass\n")}) == 6,
        "dropped: a top-level statement, a write by del, by any method, by a nested target in an unreached function,"
        " a decorator on a parser":
            k0 not in {parser_source_key(me.replace("\nDEFAULT_INFRA_KEYS, ", '\nINFRA_KEYS.append((r"reset", "INFRA reset"))\n'
                                                                         "DEFAULT_INFRA_KEYS, ", 1)),
                       *(edited("def load_repo_config(args):\n", f"    {w}\n")
                         for w in ("del INFRA_KEYS[0]", "INFRA_KEYS.reverse()", "INFRA_KEYS[0][0].x = 1")),
                       parser_source_key(me.replace("\ndef clean(line):\n", "\n@functools.cache\ndef clean(line):\n", 1))},
        "dropped: a reached global written in the __main__ guard, by subscript or by name":
            k0 not in {edited('if __name__ == "__main__":\n', f"    {w}\n")
                       for w in ("PARSERS['phpunit'] = PARSERS['infra']", "INFRA_KEYS = []")},
    }
    cases = dict(cases, parse_cache_key=None)
    st.done = len(cases)
    if not all(pk.values()):
        failed.append("parse_cache_key")
        print(f"FAIL parse_cache_key: {[k for k, v in pk.items() if not v]}", file=sys.stderr)
    # parse prefilter: FATAL searched only on lines holding "Fatal error:", INFRA once per distinct line (parse_infra);
    # an INFRA line that parse_phpunit would make a timeout or phpunit-error record is parse_infra's only
    class Counted:
        def __init__(self, rx):
            self.rx, self.n = rx, 0

        def search(self, line):
            self.n += 1
            return self.rx.search(line)
    real_fatal, real_infra = FATAL, INFRA
    body = [f"  {'.' * 40} {k:4d} / 300 Foo\\T{k}Test::test{k % 50}" for k in range(300)] + [
        "PHP Fatal error:  Allowed memory size exhausted", "Fatal error: Uncaught Error in /src/Symfony/A/B.php:3",
        "x.zip is a corrupted zip archive", "Timeout src/Symfony/Component/Process", "There was 1 failure:", "",
        "1) Foo\\BarTest::testBaz", "boom"]
    globals().update(FATAL=Counted(real_fatal), INFRA=Counted(real_infra))
    try:
        got = parse_lines(list(body))[0]
        calls = (FATAL.n, INFRA.n)
    finally:
        globals().update(FATAL=real_fatal, INFRA=real_infra)
    apply_parser_config({"infra": [["Timeout src/", "INFRA timeout"], ["error occurred inside PHPUnit", "INFRA phpunit"]]})
    try:
        owned = sorted((r["kind"], r["key"]) for r in parse_lines(["Timeout src/Symfony/Component/Process", "An error occurred inside PHPUnit."])[0])
    finally:
        apply_parser_config({})
    pf = {
        "FATAL searched on the 2 fatal lines only": calls[0] == 2,
        "INFRA searched once per distinct line, plus the Timeout record candidate": calls[1] == len(set(body)) + 1,
        "records: fatal, test, timeout": sorted(r["kind"] for r in got) == ["fatal", "test", "timeout"],
        "an INFRA Timeout or PHPUnit error line: an infra record only": owned
            == [("infra", "INFRA phpunit"), ("infra", "INFRA timeout")],
    }
    cases = dict(cases, parse_prefilter=None)
    st.done = len(cases)
    if not all(pf.values()):
        failed.append("parse_prefilter")
        print(f"FAIL parse_prefilter: {[k for k, v in pf.items() if not v]}; calls {calls}, kinds {[r['kind'] for r in got]},"
              f" owned {owned}",
              file=sys.stderr)
    # resolve without --full-logs: annotations come from cache/annotations/ on the next run (an error is not cached),
    # unless --refetch; the stored log is grepped in one streamed pass, as grep_lines on the whole text
    def fake_gh_ann(*argv, raw=False):
        path = argv[-1]
        netcalls.append(path)
        jid = int(path.split("/")[-2])
        if path.endswith("/annotations"):
            if jid == 803:
                raise RuntimeError("502 Bad Gateway")
            return json.dumps([{"annotation_level": "failure", "message": "boom"}] if jid == 801 else [])
        return f"setup {jid}\nProcess completed with exit code 1\n"  # nothing the tail grep takes
    rc = {}
    globals()["gh"] = fake_gh_ann
    try:
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
                for jid in (801, 802, 803):
                    f.write(json.dumps({"run_id": 80, "job_id": jid, "job": f"j{jid}", "branch": "7.4", "kind": "unattributed",
                                        "key": f"UNATTRIBUTED j{jid}", "excerpt": ""}) + "\n")
            rn = argparse.Namespace(dir=fx, jobs=None, log_urls=None, no_gh=False, full_logs=False, skip_branches=[],
                                    parallel=2, refetch=False)
            runs = []
            for refetch in (False, False, True):
                del netcalls[:]
                cmd_resolve(argparse.Namespace(**{**vars(rn), "refetch": refetch}))
                runs.append((sorted(netcalls), jload(os.path.join(fx, "resolve.json"))))
            rc["first run: one annotation call per job"] = [c for c in runs[0][0] if c.endswith("/annotations")] == [
                f"repos/{REPO}/check-runs/{j}/annotations" for j in (801, 802, 803)]
            rc["second run: only the failed annotation call again, no log call"] = runs[1][0] == [
                f"repos/{REPO}/check-runs/803/annotations"]
            rc["same resolve.json on every run"] = runs[0][1] == runs[1][1] == runs[2][1] and [
                r["source"] for r in runs[0][1]] == ["annotations", "full log", "full log"]
            del netcalls[:]
            old = [dict(r, fetch="gh api ok" if r["job_id"] == 801 else "gh api failed: HTTP 410" if r["job_id"] == 802 else
                        "gh api failed: HTTP 502") for r in runs[2][1]]
            jdump(os.path.join(fx, "resolve.json"), old)
            import shutil
            shutil.rmtree(os.path.join(fx, "cache"))
            cmd_resolve(argparse.Namespace(**{**vars(rn), "full_logs": True, "keep_rows": True}))
            now = jload(os.path.join(fx, "resolve.json"))
            rc["scan without a cache: settled rows kept, only the passing failure asked again"] = (
                now[:2] == old[:2] and [r["job_id"] for r in now] == [801, 802, 803] and bool(netcalls)
                and all("803" in c for c in netcalls))
            rc["scan-report counts the asked jobs only"] = resolve_fetch_errors(rn) == (0, 0)
            rc["--refetch asks again"] = len([c for c in runs[2][0] if c.endswith("/annotations")]) == 3
    finally:
        globals()["gh"] = real_gh

    def grep_whole(text, limit=40):  # grep_lines as it was, on the whole text, for the streamed one to match
        lines, out = [clean(x) for x in text.splitlines()], []
        for i, l in enumerate(lines):
            if GREP.search(l):
                for b in [l] + ([lines[i + 1].strip()] if re.match(r"^\s*\d+x", l) and i + 1 < len(lines) else []):
                    b = scrub(b)[:220]
                    if b and b not in out:
                        out.append(b)
        return out[:limit]
    texts = [open(x, encoding="utf-8", errors="replace").read() for x in sorted(glob.glob(os.path.join(here, "selftest*", "*.log")))]
    texts.append("".join(f"  {k}x: deprecated {k % 7}\n    in Foo::test{k}\n" for k in range(60)) + "  3x: last\n")
    rc["grep_stream equals grep_lines on the whole text"] = all(
        grep_stream(iter(t.splitlines()), n) == grep_whole(t, n) for t in texts for n in (3, 40))
    cases = dict(cases, resolve_cache=None)
    st.done = len(cases)
    if not all(rc.values()):
        failed.append("resolve_cache")
        print(f"FAIL resolve_cache: {[k for k, v in rc.items() if not v]}; calls {[r[0] for r in runs]}", file=sys.stderr)
    # incremental parse: a second `all` with no input change parses no log and writes the same files; a changed log
    # is parsed again alone; a parser config change or --full parses every log; log_lines splits as splitlines()
    def snapshot(d):
        return {os.path.relpath(x, d): open(x, "rb").read() for x in sorted(
            glob.glob(os.path.join(d, "*.jsonl")) + glob.glob(os.path.join(d, "out", "*.*"))
            + glob.glob(os.path.join(d, "out", "candidates", "*"))) if not x.endswith("STAMP")}
    inc = {}
    with tempfile.TemporaryDirectory() as fx:
        jdump(os.path.join(fx, "scan.json"), {})
        for jid in (91, 92, 93):
            jdump(os.path.join(fx, "cache", "runs", f"{jid}.json"), {"id": jid, "workflow": "u.yml", "branch": "7.4",
                                                                     "event": "push", "sha": f"s{jid}", "created_at": "2026-11-02"})
            save_job(argparse.Namespace(dir=fx), jid, jid, "Unit", "There was 1 failure:\n\n1) N\\ATest::testA\nIdle timeout reached\n"
                     if jid != 93 else "no test output\nProcess completed with exit code 1.\n", full=True)
        an = argparse.Namespace(dir=fx, repo=None, kb=None, strict=False, full=False)
        cmd_all(an)
        first, n1 = snapshot(fx), an.reparsed
        cmd_all(an)
        inc["second all: no log parsed, same files"] = (an.reparsed, snapshot(fx)) == (0, first) and n1 == 3
        save_job(argparse.Namespace(dir=fx), 92, 92, "Unit", "There was 1 failure:\n\n1) N\\ATest::testA\nIdle timeout reached\n"
                 "\n2) N\\ATest::testB\nboom\n\nmore\n", full=True)
        cmd_parse(an)
        n3, changed = an.reparsed, snapshot(fx)
        fn = argparse.Namespace(**{**vars(an), "full": True})
        cmd_parse(fn)
        inc["a changed log alone is parsed again, as --full gives"] = (n3, fn.reparsed, snapshot(fx)) == (1, 3, changed) \
            and changed != first
        with gzip.open(os.path.join(fx, "cache", "logs", "91.log.gz"), "wt", encoding="utf-8") as f:  # same meta
            f.write("There was 1 failure:\n\n1) N\\ATest::testZ\nIdle timeout reached\n")
        cmd_parse(an)
        inc["a log rewritten under the same meta is parsed again"] = an.reparsed == 1 and any(
            '"N\\\\ATest::testZ"' in l for l in open(os.path.join(fx, "failures.jsonl"), encoding="utf-8"))
        apply_parser_config({"ci_errors": True})
        try:
            cmd_parse(an)
        finally:
            apply_parser_config({})
        inc["a parser config change parses every log"] = an.reparsed == 3
        text = "a\r\nb\rc\x0bd e\x1c\n\n\x1b[31mf\x1b[0m\ng"
        with gzip.open(os.path.join(fx, "cache", "logs", "99.log.gz"), "wt", encoding="utf-8") as f:
            f.write(text)
        inc["log_lines splits as splitlines() and cleans"] = log_lines(argparse.Namespace(dir=fx), 99) == [
            clean(l) for l in read_log(argparse.Namespace(dir=fx), 99).splitlines()] == ["a", "b", "c", "d", "e", "", "", "f", "g"]
    inc["a numbered line seen before its section still counts in it (memoized lines)"] = [r["key"] for r in parse_log(
        "1) A\\BTest::testC\nboom\nThere was 1 failure:\n\n1) A\\BTest::testC\nboom\n")[0]] == ["A\\BTest::testC"]
    inc["a component line seen again still sets it (memoized lines)"] = track_components(
        ["Testing src/A", "x", "Testing src/B", "x", "Testing src/A", "x"]) == ["src/A"] * 2 + ["src/B"] * 2 + ["src/A"] * 2
    cases = dict(cases, incremental_parse=None)
    st.done = len(cases)
    if not all(inc.values()):
        failed.append("incremental_parse")
        print(f"FAIL incremental_parse: {[k for k, v in inc.items() if not v]}", file=sys.stderr)
    # scan: the recipe's order and windows, the missed-runs count, scan.json written as kept; resolve on a new dir
    sc, calls = {}, []
    steps = ("cmd_collect", "cmd_parse", "cmd_resolve", "cmd_classify", "cmd_link", "cmd_report", "cmd_candidates")
    saved = {n: globals()[n] for n in steps}
    stored = [1]  # logs that resolve stores
    with tempfile.TemporaryDirectory() as fx:
        layout = ('{\n "events": ["push"],\n "parser": {"real_patterns": [["x", "y"]]},\n "repo": "o/r",\n'
                  ' "since": "2026-09-01",\n "until": "2026-11-20",\n "workflows": ["u.yml"]\n}\n')
        with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
            f.write(layout)
        try:
            for name in steps:
                globals()[name] = lambda a, name=name[4:]: calls.append((name, a.repo))
            globals().update(cmd_collect=lambda a: calls.append(("collect", a.since, a.until, sorted(a.parts), a.workflows)),
                             cmd_resolve=lambda a: calls.append(("resolve", a.full_logs, a.jobs, a.parallel, a.keep_rows)) or stored[0])
            sn = argparse.Namespace(dir=fx, until="2026-11-27", since=None, overlap=14, repo="/clone", kb=None, jobs=3,
                                    skip_branches=[], extract=False, archive_month=None, archive_dir=None)
            cmd_scan(sn)
            sc["recipe in order, from the overlap before the previous until"] = calls == [
                ("collect", "2026-11-06", "2026-11-27", ["all", "failed", "reruns"], ["u.yml"]), ("parse", "/clone"),
                ("resolve", True, None, 3, True), *((n, "/clone") for n in ("parse", "classify", "link", "report", "candidates"))]
            with open(os.path.join(fx, "scan.json"), encoding="utf-8") as f:
                sc["scan.json: only until and scanned_at change, layout kept"] = re.sub(
                    r',\n "scanned_at": "\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"', "", f.read()) == layout.replace("2026-11-20", "2026-11-27")
            sc["scanned_at: kept, a day behind until kept, older dropped"] = [
                scanned_at({"until": u, "scanned_at": "2026-11-20T23:58:00Z"}) for u in ("2026-11-20", "2026-11-21", "2026-11-22")
            ] == ["2026-11-20T23:58:00Z"] * 2 + [""]
            del calls[:]
            stored[0] = 0
            cmd_scan(argparse.Namespace(**{**vars(sn), "until": "2026-11-30"}))
            sc["no log stored: each step once"] = [x[0] for x in calls] == ["collect", "parse", "resolve", "classify", "link", "report", "candidates"]
            del calls[:]
            subprocess.run(["git", "init", "-q", os.path.join(fx, "repo")], check=True)
            try:
                cmd_scan(argparse.Namespace(**{**vars(sn), "until": "2026-11-30", "archive_month": "2026-11",
                                               "archive_dir": os.path.join(fx, "repo", "logs")}))
            except SystemExit:
                pass
            sc["an archive dir in a git work tree stops the scan before collect"] = calls == []
            with tempfile.TemporaryDirectory() as arch_dir:
                bad = os.path.join(arch_dir, f"{os.path.basename(fx)}-logs-2026-11.tar.xz")
                with open(bad, "wb") as f:
                    f.write(b"not an archive")
                stop = None
                try:
                    cmd_scan(argparse.Namespace(**{**vars(sn), "until": "2026-11-30", "archive_month": "2026-11",
                                                   "archive_dir": arch_dir}))
                except SystemExit as e:
                    stop = e
                except Exception as e:  # a traceback is what this case guards against
                    stop = e
                sc["a damaged month archive stops the scan before collect, with a message"] = (
                    calls == [] and isinstance(stop, SystemExit) and "damaged" in str(stop)
                    and open(bad, "rb").read() == b"not an archive")
        finally:
            globals().update(saved)
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        set_scan_value(os.path.join(fx, "scan.json"), "until", "2026-12-01")
        sc["a missing key is added"] = jload(os.path.join(fx, "scan.json")) == {"until": "2026-12-01"}
        for body in ('{"repo": "o/r", "until": "2026-11-20"}\n', '{\n "until": null\n}\n'):
            with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
                f.write(body)
            try:
                set_scan_value(os.path.join(fx, "scan.json"), "until", "2026-11-27")
            except SystemExit:
                pass
            with open(os.path.join(fx, "scan.json"), encoding="utf-8") as f:
                sc[f"a key the text edit cannot reach is refused, not added twice: {body[:12]!r}"] = f.read() == body
        nested = '{\n "known_breakages": [\n  {\n   "until": "2026-09-10"\n  }\n ]%s\n}\n'
        for top, label in ((',\n "until": "2026-11-20"', "changed"), ("", "added")):
            with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
                f.write(nested % top)
            set_scan_value(os.path.join(fx, "scan.json"), "until", "2026-11-27")
            got = jload(os.path.join(fx, "scan.json"))
            sc[f"a key also nested in known_breakages: the top-level one is {label}"] = (
                got["until"] == "2026-11-27" and got["known_breakages"] == [{"until": "2026-09-10"}])
        os.remove(os.path.join(fx, "scan.json"))
        with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        cmd_resolve(argparse.Namespace(dir=fx, log_urls=None, jobs=None, no_gh=True, refetch=False, parallel=1,
                                       full_logs=True, skip_branches=[]))
        sc["resolve on a new state dir (no failures.jsonl)"] = jload(os.path.join(fx, "resolve.json")) == []
    # scan-report: totals against a commit, each with its second count; fetch errors after the last scan marker
    rep = {}
    with tempfile.TemporaryDirectory() as gitroot:
        fx = os.path.join(gitroot, "st")
        os.makedirs(fx)
        git = lambda *a: subprocess.run(["git", "-C", gitroot, "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                        capture_output=True, check=True)

        def row(rid, concl="failure", day="05", attempt=1):
            return {"run_id": rid, "workflow": "u.yml", "event": "push", "branch": "7.4", "sha": f"s{rid}",
                    "created_at": f"2026-11-{day}T00:00:00Z", "conclusion": concl, "run_attempt": attempt}

        def write(runs, recs):
            with open(os.path.join(fx, "allruns.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r, sort_keys=True) + "\n" for r in runs)
            with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r) + "\n" for r in recs)
            cmd_parse(argparse.Namespace(dir=fx, repo=None))
        jdump(os.path.join(fx, "scan.json"), {"until": "2026-11-30"})
        write([row(1), row(2, "success")], [rec(11, "A::t", "boom")])
        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "base")
        write([row(1), row(2, "success"), row(3, day="06"), row(4, "success", "06", 2)],
              [rec(11, "A::t", "boom"), rec(31, "B::t", "Idle timeout reached"), rec(41, "B::t", "Idle timeout reached")])
        os.makedirs(os.path.join(fx, "cache"))
        with open(os.path.join(fx, "cache", "collect-progress.log"), "w", encoding="utf-8") as f:
            f.write("10:00:00 error job 9: old\n10:00:01 scan start 2026-11-30..2026-12-01, overlap from 2026-11-16\n"
                    "10:00:02 error job 7: gh api failed: HTTP 410: Gone\n10:00:03 2026-11-06 u.yml 7.4 run 3: 0 logs, 1 errors\n")
        jdump(os.path.join(fx, "resolve.json"), [{"job_id": 8, "fetch": "gh api failed: HTTP 410", "source": "none"},
                                                 {"job_id": 10, "fetch": "gh api failed: HTTP 410", "source": "annotations"},
                                                 {"job_id": 9, "fetch": "gh api ok", "source": "full log"}])
        save_job(argparse.Namespace(dir=fx), 1, 9, "Unit", "full\n", full=True)
        import contextlib
        import io as io_
        buf = io_.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io_.StringIO()):
            cmd_scan_report(argparse.Namespace(dir=fx, base="HEAD", since=None, no_gh=True))
        text = buf.getvalue()
        rep["allruns.jsonl rows, with a duplicate-id check that says what it is"] = (
            "`allruns.jsonl`: 2 -> 4 rows, added 2, lost 0, changed 0. Duplicate-id check, not an independent count (with "
            "unique run ids it always agrees), lines only one side has: +2 -0 (agree)" in text)
        rep["records added, with the record-level second count"] = (
            "Failure records: 1 -> 3, added 2, lost 0. Second method, the state dir's own failures.jsonl and runs.jsonl "
            "lines (at HEAD, on disk), joined by hand: 1 -> 3, added 2, lost 0 (agree)" in text)
        rep["backlog entries added, each count checked against BACKLOG.md"] = (
            "Backlog: 1 -> 2, added 1 {'flaky': 1}" in text and "BACKLOG.md is rendered from backlog.json): 1 -> 2, added 1 "
            "{'flaky': 1}, reclassified 0, status changed 0, lost 0 (agree)" in text)
        rep["candidate files, checked against the files candidates.json names"] = (
            "(candidates writes both): the files candidates.json names: " in text)
        rep["collect fetch errors after the last scan marker only, by status, with the jobs still missing"] = (
            "Collect fetch errors since the last `scan` marker: 1 (410: 1); 1 job named there still has no cached log "
            "(no independent second count: the per-run `N errors` come from the same counter)." in text)
        rep["resolve fetch errors, second count the jobs with no full log in cache/ (annotations too)"] = (
            "Resolve fetch errors (resolve.json): 2. Second method, its jobs with no full log in cache/: 2 (agree)."
            in text)
        rep["monthly rates from allruns.jsonl"] = "| 2026-11 | 4 | 1 (25.0 %) | 2 (50.0 %) |" in text
        rep["nothing disagrees"] = "DISAGREE" not in text
        rep["failed runs by day skipped by --no-gh"] = (
            "## Failed runs by day: runs API against runs.jsonl\n- not counted (--no-gh)." in text)
        # a run's sha changes: its records are replaced, which a net count (3 -> 3) cannot see
        git("add", "-A")
        git("commit", "-qm", "scan")
        with open(os.path.join(fx, "runs.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(dict(r, sha="other") if r["run_id"] == 3 else r) + "\n" for r in rows)
        buf = io_.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io_.StringIO()):
            cmd_scan_report(argparse.Namespace(dir=fx, base="HEAD", since=None, no_gh=True))
        text = buf.getvalue()
        rep["a replaced record is counted on both sides, not netted"] = (
            "Failure records: 3 -> 3, added 1, lost 1. Second method, the state dir's own failures.jsonl and runs.jsonl "
            "lines (at HEAD, on disk), joined by hand: 3 -> 3, added 1, lost 1 (agree)" in text)
        rep["backlog and candidates say their second count shares its source"] = (
            "Consistency check, same source (BACKLOG.md is rendered from backlog.json): " in text
            and "Consistency check, same source (candidates writes both): " in text)
        # a rebuild that loses a record: only a second count read from the state dir's own files sees it
        real_parse, parses = cmd_parse, []

        def lossy_parse(a):  # the second rebuild is the state dir now
            real_parse(a)
            parses.append(a.dir)
            if len(parses) != 2:
                return
            path = os.path.join(a.dir, "failures.jsonl")
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
            lines.remove(next(l for l in lines if '"jobs"' in l))
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(lines)
        buf = io_.StringIO()
        try:
            globals()["cmd_parse"] = lossy_parse
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io_.StringIO()):
                cmd_scan_report(argparse.Namespace(dir=fx, base="HEAD", since=None, no_gh=True))
        finally:
            globals()["cmd_parse"] = real_parse
        rep["a record lost by the rebuild is a DISAGREE"] = any(
            l.startswith("- Failure records:") and "DISAGREE" in l for l in buf.getvalue().splitlines())
    # failed runs by day: the runs API listing (a week and an event a call), then each day against runs.jsonl
    calls = []
    run_ = lambda i, hour, ev, head, owner, end: {"id": i, "created_at": f"2026-11-03T{hour}:00:00Z", "event": ev, "head_branch": head,
                                                  "head_owner": owner, "conclusion": end}
    lines = {("created=2026-11-01..2026-11-07", "event=pull_request"): [run_(5, 10, "pull_request", "feat", "fork", "failure")],
             ("created=2026-11-01..2026-11-07", "event=push"): [run_(6, 11, "push", "5.4", None, "failure"), run_(7, 12, "push", "5.4", None, "success")]}
    try:
        globals()["gh"] = lambda *a, **k: calls.append(a) or listing_answer(*a, runs=lines.get(
            (next(x for x in a if x.startswith("created=")), next(x for x in a if x.startswith("event="))), []))
        got = api_failed_runs({"workflows": ["u.yml"], "events": ["push", "pull_request"]}, "2026-11-01", "2026-11-09")
    finally:
        globals()["gh"] = real_gh
    rep["failed runs: a week and an event a call, branch labelled as run_branch"] = (
        len(calls) == 4
        and got == {5: {"date": "2026-11-03", "created_at": "2026-11-03T10:00:00Z", "event": "pull_request",
                        "base": None, "branch": "fork:feat"},
                    6: {"date": "2026-11-03", "created_at": "2026-11-03T11:00:00Z", "event": "push", "base": None,
                        "branch": "5.4"}})
    pr = lambda rid: {"date": "2026-11-03", "created_at": "", "event": "pull_request", "base": None, "branch": f"f:b{rid}"}
    api_ = {1: pr(1), 2: pr(2), 3: pr(3), 4: dict(pr(4), event="push")}
    real_bases = add_bases
    try:
        globals()["add_bases"] = lambda a, runs: [r.update(base="5.4") for r in runs] and runs
        looked = api_bases(None, api_, {1: {}}, {2: {"base": "main"}})
    finally:
        globals()["add_bases"] = real_bases
    rep["failed runs: bases looked up as collect does, only for PR runs neither file explains"] = (
        [r["branch"] for r in looked] == ["f:b3"] and api_[3]["base"] == "5.4" and api_[1]["base"] is None)
    day = lambda d, b="7.4": {"date": f"2026-11-0{d}", "event": "push", "branch": b, "base": None}
    led = lambda d, wf="u.yml": {"conclusion": "failure", "workflow": wf, "event": "push", "date": f"2026-11-0{d}"}
    sc = {"workflows": ["u.yml"], "events": ["push"], "out_of_scope_branches": ["5.4"]}
    api_, ledger_ = {1: day(3), 2: day(3, "5.4"), 3: day(4), 4: day(4)}, {1: led(3), 7: led(5), 8: led(5, "other.yml")}
    listed_ = {3: {"conclusion": "failure", "created_at": "2026-11-08T00:00:00Z"}}
    got = failed_runs_by_day(api_, ledger_, listed_, sc, "2026-11-01", "2026-11-09")
    rep["failed runs by day: each difference named, a collect gap is a DISAGREE"] = got == [
        "- 2026-11-01..2026-11-09, scan.json workflows and events: runs API 4 failed runs, runs.jsonl 2 rows of "
        "conclusion failure; 0 days agree, 3 differ (DISAGREE: 2 runs not explained, investigate before writing it "
        "down). Second method: the runs API queried now; expected differences are a branch in out_of_scope_branches, "
        "a run re-run green since `collect` and a run created after the last one allruns.jsonl lists.",
        "| day | runs API | runs.jsonl | differences |", "|---|---|---|---|",
        "| 2026-11-03 | 2 | 1 | API only, out_of_scope_branches: 1 (2) |",
        "| 2026-11-04 | 2 | 0 | API only, in allruns.jsonl (failure), no runs.jsonl row: 1 (3); API only, not in "
        "allruns.jsonl: 1 (4) |",
        "| 2026-11-05 | 0 | 1 | runs.jsonl only, not failed in the runs API now: 1 (7) |"]
    late = dict(day(9), created_at="2026-11-09T18:00:00Z")
    got = failed_runs_by_day({1: day(3), 2: day(3, "5.4"), 9: late}, {1: led(3)}, listed_, sc, "2026-11-01", "2026-11-09")
    rep["failed runs by day: expected differences only (out of scope, created after the listing) agree"] = (
        "(agree: every difference is expected)" in got[0]
        and "API only, created after the last run allruns.jsonl lists: 1 (9)" in got[-1])
    cases = dict(cases, scan_report=None)
    st.done = len(cases)
    if not all(rep.values()):
        failed.append("scan_report")
        print(f"FAIL scan_report: {[k for k, v in rep.items() if not v]}\n{text}", file=sys.stderr)
    # extract: Collision listing, failure block, summary, the lines before ##[error]; a committable file per job
    ts = "2026-11-02T10:00:{:02d}.0000000Z "
    log = [ts.format(i % 60) + l for i, l in enumerate(
        ["##[group]Run php artisan test", "setup noise"] + [f"noise {k}" for k in range(40)] +
        ["   PASS  Tests\\Unit\\OkTest", "  ✓ it works", "", "   FAIL  Tests\\Unit\\BadTest", "  ✓ first",
         "  \x1b[31m⨯\x1b[39m it breaks                0.10s", "  ✓ last", "", "  ──────", "   FAILED  Tests\\Unit\\BadTest > it breaks",
         "  Failed asserting that false is true. See https://example.test/x?sig=secret", "", "  at tests/Unit/BadTest.php:12"] +
        [f"filler {k}" for k in range(30)] +
        ["  Tests:    1 failed, 2 passed (3 assertions)", "  Duration: 1.00s", "##[error]Process completed with exit code 1."])]
    ext = extract_text(log, "# job 5")
    xl = ext.splitlines()
    xt = {
        "header with the line count and the version": xl[0] == f"# job 5 ({len(log)} lines; extract v{EXTRACT_VERSION})",
        "step header kept, its noise not": xl[1].startswith("1: ") and "Run php artisan test" in xl[1] and xl[2] == "...",
        "failed test with 3 lines before, 1 after, timestamps kept": any(
            l.startswith(f"{46}: 2026-11-02T10:00:45") and l.endswith("FAIL  Tests\\Unit\\BadTest") for l in xl)
            and any(l.startswith("47: ") for l in xl) and any(l.startswith("49: ") for l in xl)
            and not any(l.startswith("43: ") for l in xl),
        "colours stripped": not any("\x1b" in l for l in xl),
        "failure block until the next header, URL cut to its host": any(
            "Failed asserting that false is true. See example.test" in l for l in xl) and "secret" not in ext,
        "summary kept": any("Tests:    1 failed" in l for l in xl) and any("Duration: 1.00s" in l for l in xl),
        "the 25 lines before ##[error] and 2 after": [l.split(":")[0] for l in extract_text(
            [f"n{k}" for k in range(40)] + ["##[error]boom", "a", "b", "c"], "#").splitlines()[1:]]
            == ["..."] + [str(k) for k in range(16, 44)],
        "a far class header is kept with its failed test": "1: " + "   FAIL  Tests\\Unit\\FarTest" in extract_text(
            ["   FAIL  Tests\\Unit\\FarTest"] + ["  ✓ ok"] * 10 + ["  ⨯ breaks"], "#"),
        "PHPUnit numbered failure is a block": extract_text(["1) A\\BTest::testC", "boom", "x"], "#").splitlines()[1:]
            == ["1: 1) A\\BTest::testC", "2: boom", "3: x"],
    }
    with tempfile.TemporaryDirectory() as fx:
        en = argparse.Namespace(dir=fx, refresh=False)
        save_job(en, 7, 70, "Unit", "\n".join(log) + "\n", full=True)
        cmd_extract(en)
        path = os.path.join(fx, EXTRACT_DIR, "70.txt")
        first = open(path, encoding="utf-8").read()
        xt["one file per job in <dir>/extracts/"] = first == extract_text(log, "# job 70 run 7 Unit")
        with open(path, "w", encoding="utf-8") as f:
            f.write(first.replace(f"extract v{EXTRACT_VERSION})", "extract v0)", 1))
        cmd_extract(en)
        xt["a file of an older version is rewritten"] = open(path, encoding="utf-8").read() == first
        with open(path, "a", encoding="utf-8") as f:
            f.write("kept\n")
        os.utime(log_file(en, 70), (0, 0))  # times set by hand: two writes within one clock step get the same one
        cmd_extract(en)
        xt["a current file is kept without --refresh"] = open(path, encoding="utf-8").read().endswith("kept\n")
        save_job(en, 7, 70, "Unit", "\n".join(log + ["one more line"]) + "\n", full=True)
        os.utime(log_file(en, 70), (1, 1))
        os.utime(path, (1, 1))  # replaced within the clock step of the extract
        cmd_extract(en)
        xt["a file whose log was replaced is rewritten"] = open(path, encoding="utf-8").read() == extract_text(
            log + ["one more line"], "# job 70 run 7 Unit")
        same_len = log + ["one other line"]
        os.unlink(p(en, "cache", "jobs", "70.json"))
        save_job(en, 7, 70, "Unit", "\n".join(same_len) + "\n", full=True)
        os.utime(path, (0, 0))  # the extract predates the replaced log
        cmd_extract(en)
        xt["a log replaced with the same line count rewrites its extract"] = (
            open(path, encoding="utf-8").read() == extract_text(same_len, "# job 70 run 7 Unit"))
        os.utime(log_file(en, 70), (0, 0))
        reads, real_raw = [], raw_log_lines
        try:
            globals()["raw_log_lines"] = lambda a, j: reads.append(j) or real_raw(a, j)
            cmd_extract(en)
        finally:
            globals()["raw_log_lines"] = real_raw
        xt["an extract newer than its log is kept without reading the log"] = reads == []
        # archive: the logs of one month, outside any git work tree, same bytes twice
        save_job(en, 8, 80, "Unit", "december log\n", full=True)
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"run_id": 7, "date": "2026-11-02"}) + "\n" + json.dumps({"run_id": 8, "date": "2026-12-01"}) + "\n")
        with tempfile.TemporaryDirectory() as out:
            import tarfile
            a1 = open(archive_logs(en, "2026-11", out), "rb").read()
            a2 = open(archive_logs(en, "2026-11", out), "rb").read()
            with tarfile.open(os.path.join(out, f"{os.path.basename(fx)}-logs-2026-11.tar.xz")) as tar:
                names = tar.getnames()
                body = tar.extractfile("logs/70.log").read().decode()
            xt["archive: that month's logs and metas, decompressed, same bytes twice"] = (
                names == ["jobs/70.json", "logs/70.log"] and body == read_log(en, 70) and a1 == a2)
            # a pruned cache must not shrink the month's archive: union, the cached copy wins
            save_job(en, 7, 71, "Unit", "second log\n", full=True)
            archive_logs(en, "2026-11", out)
            os.unlink(log_file(en, 70))
            save_job(en, 7, 71, "Unit", "second log\nfetched again\n", full=True)
            arch = archive_logs(en, "2026-11", out)
            merged = open(arch, "rb").read()
            with tarfile.open(arch) as tar:
                names = {n: tar.extractfile(n).read().decode() for n in tar.getnames()}
            xt["archive: a member no longer cached is kept, the cached copy wins"] = (
                list(names) == ["jobs/70.json", "logs/70.log", "jobs/71.json", "logs/71.log"]
                and names["logs/70.log"] == body and names["logs/71.log"] == "second log\nfetched again\n")
            os.unlink(p(en, "cache", "jobs", "70.json"))
            save_job(en, 7, 70, "Unit", "\n".join(same_len) + "\n", full=True)
            with tempfile.TemporaryDirectory() as out2:
                xt["archive: a merge gives the bytes of one write from a full cache"] = (
                    open(archive_logs(en, "2026-11", out2), "rb").read() == merged)
            os.unlink(log_file(en, 70))
            os.unlink(log_file(en, 71))
            xt["archive: nothing cached for the month leaves the archive as it is"] = (
                archive_logs(en, "2026-11", out) is None and open(arch, "rb").read() == merged)
        with tempfile.TemporaryDirectory() as other, tempfile.TemporaryDirectory() as outside:
            subprocess.run(["git", "init", "-q", other], check=True)
            os.symlink(other, os.path.join(outside, "link"))
            refused = []
            for dest in (os.path.join(other, "new", "dir"), os.path.join(outside, "link", "x")):
                try:
                    archive_dest("2026-11", dest)
                except SystemExit:
                    refused.append(dest)
            xt["archive: refused in any git work tree, through a symlink too"] = len(refused) == 2
            try:
                archive_dest("2026-13", outside)
                xt["archive: a month that is not YYYY-MM is refused"] = False
            except SystemExit:
                xt["archive: a month that is not YYYY-MM is refused"] = True
    cases = dict(cases, extract_archive=None)
    st.done = len(cases)
    if not all(xt.values()):
        failed.append("extract_archive")
        print(f"FAIL extract_archive: {[k for k, v in xt.items() if not v]}\n{ext}", file=sys.stderr)
    cases = dict(cases, scan_command=None)
    st.done = len(cases)
    if not all(sc.values()):
        failed.append("scan_command")
        print(f"FAIL scan_command: {[k for k, v in sc.items() if not v]}; calls {calls}", file=sys.stderr)
    named = {"notice_kind": selftest_notice,
             "allruns_listing": selftest_listing,
             "subject_kind": selftest_subject_kind,
             "sig_path": selftest_sig_path,
             "flaky_patterns": selftest_flaky_patterns,
             "failed_command": selftest_failed_command,
             "clear_fix": selftest_clear_fix,
             "board_groups": selftest_board_groups,
             "site_fix_cards": selftest_site_fix_cards,
             "progress": selftest_progress,
             "pages": selftest_pages,
             "broken_runs": selftest_broken_runs,
             "mass_alerts": selftest_mass_alerts,
             "step_alerts": selftest_step_alerts,
             "red_branches": selftest_red_branches,
             "wontfix_repeats": selftest_wontfix_repeats,
             "regressed": selftest_regressed,
             "on_file": selftest_on_file,
             "upstream_changes": selftest_upstream_changes,
             "claim": selftest_claim,
             "close": selftest_close,
             "gitlab": selftest_gitlab,
             "pr_status": selftest_pr_status,
             "method_paths": selftest_method_paths,
             "trials": selftest_trials,
             "worktrees": selftest_worktrees,
             "rules": selftest_rules,
             "nightly": selftest_nightly,
             "scan-all": selftest_scan_all,
             "next": selftest_next}
    # Each group sets module globals of its own, so each runs in a process of its own; the slowest first.
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(min(6, os.cpu_count() or 1)) as pool:
        jobs = {name: pool.submit(fn) for name, fn in {"": selftest_suggested, **named}.items()}
        groups_ = dict(jobs.pop("").result(), **{name: job.result() for name, job in jobs.items()})
    for name, checks in groups_.items():
        cases = dict(cases, **{name: None})
        if not all(checks.values()):
            failed.append(name)
            print(f"FAIL {name}: {[k for k, v in checks.items() if not v]}", file=sys.stderr)
    print(f"selftest: {len(cases) - len(failed)}/{len(cases)} passed" + (" (expected files rewritten)" if args.update else ""),
          file=sys.stderr)
    if failed:
        raise SystemExit(1)


def selftest_pr_status():
    """board/pr_status.py finds the pull request of a fix branch, and never another contributor's: {check: passed}."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("pr_status", os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "board", "pr_status.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def pull(n, owner, ref, repo="r-fork"):
        return {"number": n, "html_url": f"u/{n}", "user": {"login": owner},
                "head": {"ref": ref, "repo": {"full_name": f"{owner}/{repo}"} if repo else None}}

    def find(api, search=(), shas=None, fork="Me/r-fork"):
        def gh(path, *a):
            asked.append((path, a))
            return ({"items": list(search)}, None) if path == "search/issues" else (None, "HTTP 403") if api is None else (api, None)
        m.gh = gh
        m.heads = lambda repo, *refs: None if shas is None else {
            r: s for r, s in shas.items() if r in refs or refs == ("refs/heads/*",) and r.startswith("refs/heads/")}
        return m.find_pr("o/r", "fix-a", fork)
    ours, longer, other = pull(1, "Me", "fix-a"), pull(2, "Me", "fix-a-b"), pull(3, "you", "fix-a")
    tip = {"refs/heads/fix-a": "s1", "refs/pull/1/head": "s1", "refs/pull/2/head": "s2", "refs/pull/3/head": "s3"}
    got, asked = {}, []
    find([ours])
    path, params = asked[0]

    class Host:
        def graphql(self, query, **kw):
            return {"project": {"mergeRequests": {"nodes": [dict(
                iid=n, webUrl=f"https://h.x/o/r/-/merge_requests/{n}", state="opened", draft=False, diffHeadSha="s", updatedAt="2026-01-01",
                userNotesCount=0, headPipeline=None, sourceProject={"fullPath": src}) for n, src in ((5, "you/r"), (4, "issue/r-1"))]}}}
    m.gitlab = lambda host: Host()
    rec = {"id": "x", "host": "h.x", "repo": "o/r", "fix_branch": "fix-a"}
    got["gitlab"], got["gitlab, no fork"] = m.gitlab_record({**rec, "fork_repo": "issue/r-1"}), m.gitlab_record(rec)
    return {
        "api: our branch": find([ours]) == ("u/1", None),
        "api: asked by owner and branch, closed ones too": path == "repos/o/r/pulls" and {"head=me:fix-a", "state=all"} <= set(params),
        "api: a longer branch name is not ours": find([longer]) == ("", None),
        "api: the newest of several": find([ours, pull(7, "Me", "fix-a"), longer]) == ("u/7", None),
        "api: a deleted fork is still ours": find([pull(1, "Me", "fix-a", None)]) == ("u/1", None),
        "api: the same branch in another fork of ours": find([pull(1, "Me", "fix-a", "r2")]) == ("", None),
        "no api: confirmed by the commit, wherever the search puts it": find(None, [other, longer, ours], tip) == ("u/1", None),
        "no api: another's branch of the same name is none": find(None, [other], tip) == ("", None),
        "no api: one of ours that is not confirmed is unknown": find(None, [longer], tip)[0] is None,
        "no api: the pull request of another branch of ours is none": find(None, [longer], {**tip, "refs/heads/fix-a-b": "s2"}) == ("", None),
        "no api: git refused is unknown": find(None, [ours])[0] is None,
        "no fork_repo is unknown": find([ours], fork="") == (None, "no fork_repo given"),
        "gitlab: the merge request of our project": got["gitlab"].get("new_pr_url", "").endswith("/4"),
        "gitlab: no fork_repo is unknown": got["gitlab, no fork"]["state"] == "unknown"}


def selftest_listing():
    """parse completes run fields from allruns.jsonl (a bare PR branch, a `?` row), in runs.jsonl and the records, and
    the classify warning names the cause of each pair left without allruns.jsonl data: {check: passed}."""
    import contextlib
    import io
    c = {}
    pr = {"event": "pull_request", "workflow": "u.yml"}
    c["unit: a bare PR branch takes the listing's owner label"] = with_listing(
        dict(pr, branch="fix"), dict(pr, branch="a:fix"))["branch"] == "a:fix"
    c["unit: an owner label is kept against a bare listing"] = with_listing(
        dict(pr, branch="a:fix"), dict(pr, branch="fix"))["branch"] == "a:fix"
    c["unit: another branch's label is not taken"] = with_listing(
        dict(pr, branch="fix"), dict(pr, branch="a:fix2"))["branch"] == "fix"
    c["unit: a push branch is not relabelled"] = with_listing(
        {"event": "push", "branch": "fix"}, {"event": "push", "branch": "a:fix"})["branch"] == "fix"
    c["unit: no listing, no change"] = with_listing(dict(pr, branch="fix"), None) == dict(pr, branch="fix")
    log = ("There was 1 failure:\n\n1) A\\BTest::testX\nFailed asserting that false is true.\n\n"
           "/src/tests/BTest.php:12\n\nFAILURES!\nTests: 1, Assertions: 1, Failures: 1.\n")
    unknown = {"branch": "?", "workflow": "?", "event": "?", "sha": "?", "date": ""}
    ledger = [  # run id, runs.jsonl fields (as an older collect stored them), allruns.jsonl row or None
        (1, dict(pr, branch="fix", sha="s1", date="2026-11-01"), dict(pr, branch="a:fix", base="main")),
        (2, unknown, dict(pr, branch="b:feat")),
        (3, {"event": "push", "workflow": "u.yml", "branch": "main", "sha": "s3", "date": "2026-11-03"},
         {"event": "push", "workflow": "u.yml", "branch": "main"}),
        (4, {"event": "push", "workflow": "u.yml", "branch": "5.4", "sha": "s4", "date": "2026-11-04"}, None),
        (5, dict(pr, branch="c:plain", sha="s5", date="2026-11-05"), dict(pr, branch="plain")),
        (6, {"event": "push", "workflow": "u.yml", "branch": "dev", "sha": "s6", "date": "2026-10-20"}, None),
    ]
    with tempfile.TemporaryDirectory() as sd:
        ns = argparse.Namespace(dir=sd, repo=None, full=False)
        jdump(os.path.join(sd, "scan.json"), {"out_of_scope_branches": ["5.4"]})
        jdump(os.path.join(sd, "manual.json"), {})
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f, \
                open(os.path.join(sd, "allruns.jsonl"), "w", encoding="utf-8") as fa:
            for rid, fields, listed in ledger:
                f.write(json.dumps(dict(fields, run_id=rid, conclusion="failure", failed_job_ids=[rid * 10],
                                        parsed_job_ids=[rid * 10])) + "\n")
                if listed:
                    fa.write(json.dumps(dict(listed, run_id=rid, sha=f"s{rid}", conclusion="failure", run_attempt=1,
                                             created_at=f"2026-11-0{rid}T10:00:00Z")) + "\n")
        put_failures(ns, [dict(fields, run_id=rid, job_id=rid * 10, job="Unit", key="A\\BTest::testX", kind="test",
                                 section="failure", excerpt="Failed asserting that false is true.", component=None,
                                 sig=sig_of("test", "Failed asserting that false is true."))
                            for rid, fields, _ in ledger])
        cached_run = {"id": 1, "branch": "fix", "event": "pull_request", "workflow": "u.yml",
                      "created_at": "2026-11-01T10:00:00Z"}
        jdump(os.path.join(sd, "cache", "runs", "1.json"), cached_run)
        save_job(ns, 1, 11, "Unit", log, full=True)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cmd_classify(ns)
            before = err.getvalue()
            cmd_parse(ns)
            first = open(os.path.join(sd, "runs.jsonl"), encoding="utf-8").read()
            cmd_parse(ns)
            again = open(os.path.join(sd, "runs.jsonl"), encoding="utf-8").read()
            err.truncate(0)
            err.seek(0)
            cmd_classify(ns)
            after = err.getvalue()
        rows = load_ledger(ns)
        c["runs.jsonl: the bare PR branch gets the owner label and the listing's base"] = (
            rows[1]["branch"], rows[1].get("base")) == ("a:fix", "main")
        c["runs.jsonl: a ? row takes every field of the listing"] = {k: rows[2][k] for k in unknown} == {
            "branch": "b:feat", "workflow": "u.yml", "event": "pull_request", "sha": "s2", "date": "2026-11-02"}
        c["runs.jsonl: push rows and an owner label unchanged"] = (
            rows[3]["branch"], rows[5]["branch"], rows[6]["branch"]) == ("main", "c:plain", "dev")
        recs = load_failures(ns)
        c["records: the cached job and the stored one of the run both relabelled"] = sorted(
            (r["job_id"], r["branch"]) for r in recs if r["run_id"] == 1) == [(10, "a:fix"), (11, "a:fix")]
        c["cache/runs/ file left as stored"] = jload(os.path.join(sd, "cache", "runs", "1.json")) == cached_run
        c["a second parse writes the same runs.jsonl"] = first == again
        c["warning before: 5 pairs, the bare label and the ? row among them"] = (
            "no allruns.jsonl data for 5 workflow/branch pairs" in before)
        c["warning after: unlisted runs with their window, out-of-scope apart"] = after.strip().endswith(
            "no allruns.jsonl data for 3 workflow/branch pairs: series detection off there: 2 with runs "
            "allruns.jsonl does not list (run `collect --all-runs --since 2026-10-20 --until 2026-11-05`); "
            "1 on out_of_scope_branches only, which collect --all-runs skips")
    return c


def selftest_notice():
    """Cases of kind `notice` (a PHPUnit or PHP notice section): parse, the read of a stored record, classify,
    candidates and suggestions, on a synthetic state dir: {check: passed}."""
    import contextlib
    import io
    c = {}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "selftest", "phpunit-notice.log"),
              encoding="utf-8") as f:
        parsed = parse_log(f.read())[0]
    by_section = {}
    for r in parsed:
        by_section.setdefault(r["section"], set()).add(r["kind"])
    c["parse: a PHPUnit notice and a PHP notice give kind notice"] = by_section.get("notice") == {"notice"}
    c["parse: a warning and a risky test stay kind test"] = (by_section.get("risky") == {"test"}
                                                            and "test" in by_section.get("warning", set()))
    c["parse: a PHP warning list after a notice section is not a notice"] = all(
        r["section"] == "warning" for r in parsed if r["key"].endswith("src/Report.php:55"))
    covers = "#[Covers*] and #[Uses*] attributes do not have an effect when the #[CoversNothing] attribute is used"
    c["parse: a #[Covers*] warning and a handler left by a risky test give kind notice"] = {
        r["key"]: r["kind"] for r in parse_log(
            f"1 test triggered 1 PHPUnit warning:\n\n1) N\\CTest::testA\n{covers}\n\nThere were 3 risky tests:\n\n"
            "1) N\\CTest::testB\nTest code or tested code did not remove its own error handlers\n\n"
            "2) N\\CTest::testC\nTest code or tested code did not remove its own exception handlers\n\n"
            "3) N\\CTest::testD\nThis test was aborted after 300 seconds\n")[0]} == {
        "N\\CTest::testA": "notice", "N\\CTest::testB": "notice", "N\\CTest::testC": "notice", "N\\CTest::testD": "test"}
    c["kind: the same words in a failure section stay kind test"] = test_kind("failure", covers) == "test"
    note = "No expectations were configured for the mock object for App\\Clock."
    eq = "Failed asserting that 3 matches expected 4."

    def rec(rid, key, section, kind, excerpt, branch="o:feat"):
        return {"run_id": rid, "job_id": rid * 10, "job": "Unit", "branch": branch, "workflow": "u.yml",
                "event": "pull_request", "sha": f"s{rid}", "date": f"2026-11-0{rid}", "key": key, "kind": kind,
                "section": section, "excerpt": excerpt, "component": "src/X"}
    with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
        ns = argparse.Namespace(dir=sd, repo=None)
        jdump(os.path.join(sd, "scan.json"), {})
        jdump(os.path.join(sd, "manual.json"), {})
        rows = [rec(1, "N::t", "notice", "test", note), rec(2, "N::t", "notice", "test", note, "main"),
                rec(3, "W::t", "warning", "test", "Socket disconnected"), rec(4, "R::t", "risky", "test", eq),
                rec(5, "C::t", "warning", "test", covers)]
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps({k: r[k] for k in ("run_id",) + RUN_FIELDS if k in r}) + "\n" for r in rows)
        put_failures(ns, [dict(r, kind="test", sig=sig_of("test", r["excerpt"])) for r in rows])
        stored = [json.loads(l) for l in open(os.path.join(sd, "failures.jsonl"), encoding="utf-8")]
        c["stored: a notice line of kind test, as before"] = any(
            o.get("section") == "notice" and o.get("kind") == "test" for o in stored)
        kinds = {(r["key"], r["kind"]) for r in load_failures(ns)}
        c["read: section notice gives kind notice, warning and risky stay test"] = kinds == {
            ("N::t", "notice"), ("W::t", "test"), ("R::t", "test"), ("C::t", "notice")}
        cmd_classify(ns)
        bl = jload(os.path.join(sd, "out", "backlog.json"))
        nid = f"N::t#{sig_of('test', note)}"
        e = bl.get(nid) or {}
        c["id: key#sig unchanged"] = e.get("key") == "N::t" and sig_of("notice", note) == sig_of("test", note)
        c["classify: real, notice reason"] = (e.get("kind"), e.get("classification"), e.get("reason")) == (
            "notice", "real", NOTICE_REASON)
        c["classify: kind notice whatever its occurrences"] = classify("A::t", "notice", [{"excerpt": eq, "_rerun": True}]) == (
            "real", NOTICE_REASON)
        maintained = re.compile(DEFAULT_MAINTAINED)
        feat = dict(e, classification="unknown", occurrences=[o for o in e.get("occurrences", []) if o["branch"] == "o:feat"])
        c["no suggestion, class unknown on one feature branch included"] = (
            not e.get("suggested") and not suggest_scope(feat, maintained) and suggest_scope(dict(feat, kind="test"), maintained))
        c["no candidate, class flaky override included"] = (candidate_scopes(e) == []
                                                            and candidate_scopes(dict(e, classification_override="flaky")) == [])
        c["board: new real in others/realsig, ruled in others/ruled"] = (
            board_group(e) == ["others", "realsig"] and board_group(dict(e, status="not-flaky")) == ["others", "ruled"])
    return c


def selftest_sig_path():
    """The signature of a message that names a relative path, read on Windows and on Linux: {check: passed}."""
    def same(a, b):
        return sig_of("test", a) == sig_of("test", b)
    return {
        "src\\Foo.php and src/Foo.php give one signature": same(
            "InvalidCast - src\\sub\\Foo.php:3:25 - bad", "InvalidCast - src/sub/Foo.php:3:25 - bad"),
        "two files keep two signatures": not same("src\\Foo.php is bad", "src/Bar.php is bad"),
        "a class name keeps its separators": normalise('Class "App\\Foo" not found') == 'Class "App\\Foo" not found',
        "an absolute Windows path is still <path>": normalise("in D:\\a\\app\\src\\Foo.php") == "in <path>",
    }


def selftest_flaky_patterns():
    """What the built-in flaky patterns take and leave, on a single failure of a maintained branch: {check: passed}."""
    eq = "Failed asserting that false is true."

    def cls(key, excerpt):
        return classify(key, "test", [{"excerpt": excerpt, "sha": "s1", "job_id": 1, "job": "Unit", "branch": "main"}])[0]
    return {
        "a transport that could not be reached is flaky": all(cls("N\\ATest::testA", x) == "flaky" for x in (
            "TransportException: Could not set up the AMPHP SQL transport.", "Could not count messages in AMPHP SQL.",
            'Could not acknowledge redis message "1-0".', "Could not send the message to AMPHP SQL.")),
        "an application's own Could not get is not": cls(
            "N\\ATest::testA", "InvalidArgumentException: Could not get class storage for splfileinfo") == "unknown",
        "false is true on a time or freshness test is flaky": all(cls(k, eq) == "flaky" for k in (
            "N\\HttpTest::testPause", "N\\CacheTest::testIsFreshWhenWritten", "N\\ConfigCacheTest::testBuild",
            "N\\StoreTest::testPutOffExpiration@a set", "N\\StoreTest::testKeepsTheTtl")),
        "a measured time against a bound is flaky": all(cls("N\\ATest::testA", f"Failed asserting that {x}.") == "flaky" for x in (
            "0.4885893 is less than 0.4", "38.745880126953125 is equal to 40 or is greater than 40", "7.542128086090088 is equal to 5 or is less than 5",
            "0.9970099925994873 matches expected 0.9991230964660645", "1788913084.4358 matches expected 1788913084.4173")),
        "a whole number, a short decimal or another comparison is not": all(cls("N\\ATest::testA", f"Failed asserting that {x}.") == "unknown" for x in (
            "69656288 is less than 51059904", "3 is less than 2", "1.25 matches expected 1.5", "0.33333333333333 matches expected 0.25",
            "-1793382021.977585 matches expected 600", "-1.23456 is less than 0.5", "0.123456 is identical to 0.123457")),
        "false is true on another test is not": all(cls(k, eq) == "unknown" for k in (
            "N\\ConfigTest::testPaths", "N\\UserTest::testRefreshUser", "N\\ATest::testLittleThings",
            "N\\ATest::testValidCode@expiredCard")),
    }


def selftest_failed_command():
    """The excerpt of a Symfony Process failure carries what the command said: {check: passed}."""
    def excerpt(command, exit_, *output):
        text = ["There was 1 error:", "", "1) N\\CliTest::testRun", "Symfony\\Component\\Process\\Exception\\"
                f"ProcessFailedException: The command \"{command}\" failed.", "", f"Exit Code: {exit_}", "",
                "Working directory: /tmp/CliTest_a", "", "Output:", "================", *output, "",
                "/app/tests/CliTest.php:12"]
        return parse_phpunit(text, [None] * len(text), {})[0][1]["excerpt"]
    general = "1(General error)"
    a = excerpt("php8.2 app", general, "Loading...", "Uncaught Error: Call to undefined function foo() in /app/src/A.php:3")
    b = excerpt("php8.3 app", general, "Uncaught Error: Call to undefined function foo() in /other/src/A.php:9")
    c = excerpt("php8.2 app", general, "Uncaught Error: Call to undefined function bar() in /app/src/A.php:3")
    segv = excerpt("php8.2 app", "139(Segmentation violation)")
    return {
        "the error line before the command": a == (
            'ProcessFailedException: Uncaught Error: Call to undefined function foo() - The command "php8.2 app" failed.'),
        "one error, two PHP versions: one signature": sig_of("test", a) == sig_of("test", b),
        "two errors of one command: two signatures": sig_of("test", a) != sig_of("test", c),
        "an exit code other than General error is named": segv.startswith("ProcessFailedException: Segmentation violation - "),
        "nothing said: the message as PHPUnit prints it": excerpt("php8.2 app", general, "Loading...").startswith("Symfony\\"),
    }


def selftest_clear_fix():
    """`annotate --fixed-by ''`: {check: passed}."""
    import contextlib
    import io
    c = {}
    with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
        ns = argparse.Namespace(dir=sd, repo=None)
        jdump(os.path.join(sd, "scan.json"), {})
        row = {"run_id": 1, "branch": "main", "workflow": "u.yml", "event": "push", "sha": "s1", "date": "2026-11-01"}
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        put_failures(ns, [dict(row, job_id=10, job="Unit", key="A::t", kind="test", section="failure", excerpt="boom",
                                 component=None, sig=sig_of("test", "boom"))])

        def annotate(**kw):
            cmd_annotate(argparse.Namespace(**{**dict.fromkeys(("status", "owner", "override", "notes", "append_notes",
                "board", "fixed_by", "merged_at", "fix_commit")), "dir": sd, "match": "^A::t#", "all_sigs": False, **kw}))
            return next(iter(jload(os.path.join(sd, "manual.json")).values()), {})
        m = annotate(status="fixed", notes="n", fixed_by="7", merged_at="2026-11-02", fix_commit=["main=abc"])
        c["recorded"] = m.get("fixed_by") == {"pr": 7, "merged_at": "2026-11-02", "commits": {"main": "abc"}}
        try:
            annotate(fixed_by="", merged_at="2026-11-03")
            c["'' with another fix field is refused"] = False
        except SystemExit:
            c["'' with another fix field is refused"] = "fixed_by" in next(iter(jload(os.path.join(sd, "manual.json")).values()))
        def refused(**kw):
            try:
                annotate(**kw)
                return False
            except SystemExit:
                return True
        c["--cleared recorded, beside the fix"] = annotate(cleared="7.4=2026-11-09", why="w")["fixed_by"] == {
            "pr": 7, "merged_at": "2026-11-02", "commits": {"main": "abc"}, "cleared": {"7.4": {"until": "2026-11-09", "why": "w"}}}
        c["--cleared refused: no reason, no day, no branch, a reason alone"] = all(refused(**kw) for kw in (
            {"cleared": "7.4=2026-11-10"}, {"cleared": "7.4=soon", "why": "w"}, {"cleared": "=2026-11-10", "why": "w"}, {"why": "w"}))
        c["--cleared 'BRANCH=' removes it"] = "cleared" not in annotate(cleared="7.4=")["fixed_by"]
        m = annotate(fixed_by="")
        c["--cleared refused with no fix commit"] = refused(cleared="7.4=2026-11-09", why="w")
        c["'' removes the fix record and nothing else"] = "fixed_by" not in m and (m["status"], m["notes"]) == ("fixed", "n")
    return c


def selftest_mass_alerts():
    """mass_alerts, their states, `alerts` and the runs left out around them: {check: passed}. A letter is a signature, 20
    tests a job (F 19; D one test, 20 data sets; X 150 tests, which break a run). Alerts: R green after a re-run once, and
    failed for good in the broken run 2; G re-run green after its failure was read; B between two green runs of main, runs
    of another branch, another workflow and a cancelled one beside it. None: A once between green runs, once not; S red
    next; Q red before; U after a failed run that only runs.jsonl knows; P on a fork's branch; F; D; K, which a rule
    explains. Then a GitLab pipeline, where a job is retried alone."""
    global REPO
    import contextlib
    import io
    c, repo, cfg, saved = {}, REPO, dict(CFG), dict(_GITLAB)
    text = {k: f"problem {k}{k}" for k in "RGBASQUPFDKX"}
    sig = {k: sig_of("test", v) for k, v in text.items()}
    name = {v: k for k, v in sig.items()}
    def run(rid, branch, concl, sigs="", at="", **kw):  # `read`: the conclusion in runs.jsonl; `listed`: in allruns.jsonl
        return dict({"rid": rid, "branch": branch, "concl": concl, "sigs": sigs, "at": at or f"2026-11-10T{rid:02}:00:00Z",
                     "wf": "u.yml", "read": concl, "listed": True, "jobs": {rid * 10: sigs}, "retried": []}, **kw)
    runs = [run(1, "x:a", "success", "R"), run(2, "x:b", "failure", "RX"), run(3, "x:g", "success", "G", read="failure"),
            run(10, "main", "success"), run(41, "x:z", "failure", at="2026-11-10T10:10:00Z"),
            run(42, "main", "failure", at="2026-11-10T10:20:00Z", wf="v.yml"), run(43, "main", "cancelled", at="2026-11-10T10:30:00Z"),
            run(11, "main", "failure", "BFA"), run(12, "main", "success"), run(13, "main", "failure", "SA"), run(14, "main", "failure"),
            run(15, "main", "failure", "Q"), run(16, "main", "success"), run(20, "x:p", "success"), run(21, "x:p", "failure", "P"),
            run(22, "x:p", "success"), run(30, "x:d", "success", "D"), run(40, "x:k", "success", "K", at="2026-11-10T23:00:00Z"),
            run(50, "main", "failure", "F", at="2026-11-12T00:00:00Z", listed=False), run(51, "main", "failure", "U", at="2026-11-12T05:00:00Z"),
            run(52, "main", "success", at="2026-11-12T06:00:00Z")]
    rules = [{"message": "problem KK", "label": "k", "kind": "infra"}]
    try:
        with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()) as err:
            ns = argparse.Namespace(dir=sd, repo=None, kb=None, strict=False, full=True, parse_cache=False)
            def write(runs, **scan):
                jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": "2026-11-20", "maintained_branches": ["main"],
                                                      "broken_run_max_entries": 100, "known_breakages": rules, **scan})
                rows = {"runs.jsonl": [], "allruns.jsonl": [], "failures.jsonl": []}
                for r in runs:
                    row = {"run_id": r["rid"], "branch": r["branch"], "workflow": r["wf"], "sha": f"s{r['rid']}", "date": r["at"][:10],
                           "conclusion": r["concl"], "event": "push"}
                    if r["listed"]:
                        rows["allruns.jsonl"].append(dict(row, created_at=r["at"], run_attempt=1))
                    if not r["sigs"]:
                        continue
                    ids = sorted(r["jobs"])
                    rows["runs.jsonl"].append(dict(row, conclusion=r["read"], failed_job_ids=ids, parsed_job_ids=ids,
                                                   **({"passed_on_retry_job_ids": r["retried"]} if r["retried"] else {})))
                    rows["failures.jsonl"] += [
                        dict(row, job_id=j, job=f"Unit {j}", kind="test", section="failure", excerpt=text[s], component=None,
                             key=f"{s}::t@{i}" if s == "D" else f"{s}{i % 2}::t{i}")
                        for j, sigs in r["jobs"].items() for s in sigs for i in range({"F": 19, "X": 150}.get(s, 20))]
                for n, x in rows.items():
                    with open(os.path.join(sd, n), "w", encoding="utf-8") as f:
                        f.writelines(json.dumps(r) + "\n" for r in x)
                load_repo_config(ns)
                cmd_parse(ns)
                cmd_classify(ns)
                return {name[a["sig"]]: a for a in jload(os.path.join(sd, "out", "alerts.json"))}
            def states():
                return {name[a["sig"]]: a["state"] for a in alert_states(ns)}
            def rule(s, n=20, **m):
                jdump(os.path.join(sd, "manual.json"), {f"{s}{i % 2}::t{i}#{sig[s]}": m for i in range(n)})
                return states()[s]
            def listing(**k):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    cmd_alerts(argparse.Namespace(**{**vars(ns), "all": False, "close": None, "why": None, "by": None, **k}))
                return [name[ln.split(" | ")[0]] for ln in out.getvalue().splitlines() if not ln.startswith("infra | new | INFRA k#")]
            def close(**k):
                try:
                    listing(**{"close": sig["B"], "why": "a dead server", "by": "me", **k})
                    return True
                except SystemExit:
                    return False
            got = write(runs)
            broken = [r["run_id"] for r in jload(os.path.join(sd, "out", "broken_runs.json"))["runs"]]
            c["a green re-run, even after the failure was read, or main green before and after"] = {k: a["why"] for k, a in got.items()} == {
                "R": ["rerun"], "G": ["rerun"], "B": ["between"]}
            c["the runs left out as broken count"] = (broken, got["R"]["runs"]) == ([2], [1, 2])
            c["what an alert says"] = {k: got["B"][k] for k in ("message", "tests", "runs", "branches", "last_seen")} == {
                "message": text["B"], "tests": 20, "runs": [11], "branches": ["main"], "last_seen": "2026-11-10"}
            c["open, and counted, with the new entry of the rule"] = states() == dict.fromkeys("RGB", "open") and pipe_counts(ns)["alerts"] == 4
            c["counted per repository"] = repo_pipes([sd])["o/r"]["alerts"] == 4
            c["closing needs a reason, a name and an alert"] = not (close(why=" ") or close(by=None) or close(close="0000"))
            c["closed"] = close() and states() == {"R": "open", "G": "open", "B": "closed"} and pipe_counts(ns)["alerts"] == 3
            c["`alerts` lists the open ones, --all every one"] = (sorted(listing()), sorted(listing(all=True))) == (["G", "R"], ["B", "G", "R"])
            write(runs + [run(17, "main", "failure", "B"), run(18, "main", "success")])
            c["open again in a new run"] = states()["B"] == "open"
            c["a ruling of its day leaves it open"] = [rule("R", **m) for m in (
                {"status": "not-flaky"}, {"status": "triaged"}, {"classification_override": "real"},
                {"status": "fixed", "fixed_by": {"pr": 1}})] == ["open"] * 4
            c["a cause, or a class that says it comes and goes, does not"] = [rule("R", **m) for m in (
                {"cause": "c"}, {"classification_override": "flaky"}, {"classification_override": "infra"})] == ["ruled"] * 3
            c["a cause on some of its entries leaves it open"] = rule("R", 19, cause="c") == "open"
            bl = jload(outp(ns, "backlog.json"))
            jdump(outp(ns, "backlog.json"), {k: e for k, e in bl.items() if e["sig"] != sig["R"]})
            c["no entry of it in the backlog: open"] = states()["R"] == "open"
            jdump(os.path.join(sd, "manual.json"), {})
            c["a run re-run green after its failure was read is not left out"] = (
                write([run(3, "x:g", "success", "GX", read="failure")]), jload(outp(ns, "broken_runs.json"))["runs"])[1] == []
            # a rule over entries that have a decision
            rule_ids = [f"R{i % 2}::t{i}#{sig['R']}" for i in range(20)]
            jdump(os.path.join(sd, "manual.json"), {i: {"cause": "c"} for i in rule_ids})
            err.truncate(0)
            write(runs, known_breakages=[{"message": "problem RR", "label": "r", "kind": "infra"}])
            c["the decisions a rule covers are named, not called orphans"] = (
                "`INFRA r` covers 20 entries that have a decision" in err.getvalue() and "no failures.jsonl record" not in err.getvalue())
            c["a rule keeps its failures of a run left out"] = [o["run_id"] for o in jload(outp(ns, "backlog.json"))[
                f"INFRA r#{sig_of('infra', '')}"]["occurrences"]] == [1, 2]
            jdump(os.path.join(sd, "manual.json"), {})
            # GitLab: job 51 failed, then passed on its own retry; job 52 broke the pipeline
            gl = {"gitlab": {"host": "gl.example.org"}, "repo": "g/p"}
            pipeline = [run(5, "!5", "failure", "RX", jobs={51: "R", 52: "X"}, retried=[51])]
            got = write(pipeline, **gl)
            left = jload(outp(ns, "broken_runs.json"))
            c["GitLab: a broken pipeline keeps the job that passed on its retry"] = (
                [r["run_id"] for r in left["runs"]], left["records_left_out"], got["R"]["why"], states()["R"],
                {e["key"][0] for e in jload(outp(ns, "backlog.json")).values()}) == ([5], 150, ["rerun"], "open", {"R"})
            write(pipeline, known_breakages=[{"message": "problem RR", "label": "r", "kind": "infra"}], **gl)
            c["GitLab: its infra rule gives one entry there"] = [e["key"] for e in jload(outp(ns, "backlog.json")).values()] == ["INFRA r"]
    finally:
        REPO = repo
        _GITLAB.clear()
        _GITLAB.update(saved)
        apply_parser_config(cfg)
    return c


def selftest_step_alerts():
    """step_alerts, their states and `alerts`: {check: passed}. Runs of one CI step that fails with one message, each written
    (day, branch, telling?): a telling run stands between two green runs of its branch, another is followed by a red one."""
    global REPO
    import contextlib
    import io
    c, repo, cfg, key = {}, REPO, dict(CFG), "STEP shell: command not found"
    uuid = "68951e94-0e47-4e0c-bded-0cf1963fa7{:02}"
    try:
        with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
            ns = argparse.Namespace(dir=sd, repo=None, kb=None, strict=False, full=True, parse_cache=False)
            jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": "2026-11-28", "maintained_branches": ["main"]})

            def alerts(fails, kind="setup", text="/tmp/{}.sh: line {}: symfony: command not found", rerun=()):
                rows = {"runs.jsonl": [], "allruns.jsonl": [], "failures.jsonl": []}
                for n, (day, branch, tells) in enumerate(fails, 1):
                    for i, concl in enumerate(("success", "failure", "success" if tells else "failure")):
                        rid = n * 10 + i
                        row = {"run_id": rid, "branch": branch, "workflow": f"w{n}.yml", "sha": f"s{rid}", "date": f"2026-11-{day:02}",
                               "conclusion": "success" if i == 1 and n in rerun else concl, "event": "push"}
                        rows["allruns.jsonl"].append(dict(row, created_at=f"2026-11-{day:02}T0{i}:00:00Z", run_attempt=1))
                        if i == 1:
                            rows["runs.jsonl"].append(dict(row, conclusion="failure", failed_job_ids=[rid], parsed_job_ids=[rid]))
                            rows["failures.jsonl"].append(dict(row, job_id=rid, job="Unit", kind=kind, section=kind, component=None, key=key,
                                                               excerpt=text.format(uuid.format(n), n, chr(96 + n))))
                for name, x in rows.items():
                    with open(os.path.join(sd, name), "w", encoding="utf-8") as f:
                        f.writelines(json.dumps(r) + "\n" for r in x)
                load_repo_config(ns)
                cmd_parse(ns)
                cmd_classify(ns)
                return alert_states(ns)

            def manual(**m):
                jdump(os.path.join(sd, "manual.json"), {f"{key}#{sig_of('setup', '')}": m} if m else {})
                return [a["state"] for a in alert_states(ns)]

            def listing(**k):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    cmd_alerts(argparse.Namespace(**{**vars(ns), "all": False, "close": None, "why": None, "by": None, **k}))
                return out.getvalue()
            three = [(3, "x:a", True), (3, "x:b", True), (5, "main", True)]
            got = alerts(three)
            c["3 telling runs, 2 branches, 2 days apart: one alert, script names and numbers apart"] = [
                (a["type"], a["state"], a["why"], a["runs"], a["seen_in"], a["branches"], a["first_seen"], a["last_seen"]) for a in got] == [
                ("step", "open", ["between"], [11, 21, 31], 3, ["main", "x:a", "x:b"], "2026-11-03", "2026-11-05")]
            c["counted, and listed"] = pipe_counts(ns)["alerts"] == 1 and "CI step, 3 of 3 runs tell" in listing()
            c["a cause or an accepting override rules it, `not-flaky` does not"] = [manual(**m) for m in (
                {"cause": "c"}, {"classification_override": "infra"}, {"classification_override": "flaky"}, {"status": "not-flaky"}, {})] == [
                ["ruled"]] * 3 + [["open"]] * 2
            listing(close=got[0]["sig"], why="w", by="me")
            c["closed, and open again in a new run"] = ([a["state"] for a in alert_states(ns)], [
                a["state"] for a in alerts([*three, (9, "x:c", True)])]) == (["closed"], ["open"])
            os.remove(os.path.join(sd, "alerts.json"))
            c["2 telling runs, one branch, or one day apart: none"] = [alerts(x) for x in (
                three[1:], [(d, "main", True) for d in (3, 5, 9)], [(3, "x:a", True), (3, "x:b", True), (4, "main", True)])] == [[]] * 3
            own = [(6, f"x:o{i}", False) for i in range(10)]  # what branches break themselves
            c["one run in 4 tells, the others beside it; one in 5 does not"] = [
                [(len(a["runs"]), a["seen_in"]) for a in alerts(three + own[:n])] for n in (9, 10)] == [[(3, 12)], []]
            c["a green re-run tells too"] = [(a["why"], a["runs"]) for a in alerts(
                [*three[:2], (5, "main", False)], rerun=(3,))] == [(["rerun", "between"], [11, 21, 31])]
            c["another message each time: none"] = alerts(three, text="tool-{2}: command not found") == []
            c["a failed test is not a CI step"] = alerts(three, kind="test") == []
    finally:
        REPO = repo
        apply_parser_config(cfg)
    return c


def selftest_red_branches():
    """Branches that stay red, from the scan files to the card of the site: {check: passed}. Each branch b<n> is a case, every one scanned
    to 2026-11-20; a run is (day, failing entries), "" a green one."""
    global REPO
    import contextlib
    import io
    c, repo, cfg = {}, REPO, dict(CFG)
    cases = {
        "b1": [("01", ""), ("10", "A"), ("12", "AB"), ("13", "ABC")],  # the lead: A and B, both over a week; C failed once
        "b2": [("01", ""), ("14", "A"), ("15", "A")],  # 6 days
        "b3": [("01", ""), ("10", "A"), ("10", "A")],  # one day only
        "b4": [("01", ""), ("08", "A"), ("10", "A"), ("12", "")],  # green again
        "b5": [("01", ""), ("08", "D"), ("10", "D")],  # deprecations only
        "b6": [("01", ""), ("08", "A"), ("10", "A")],  # out of scope
        "b7": [("08", "A"), ("09", "B"), ("10", "A")],  # red all along, each time another way
        "b8": [("08", "F"), ("10", "F")],  # ruled flaky
        "b9": [("12", "A")],  # one run
        "x:fork": [("08", "A"), ("10", "A")]}  # not maintained
    text = {"A": "Call to undefined method X::a()", "B": "Call to undefined method X::b()", "C": "Call to undefined method X::c()",
            "D": "Using X as a class name is deprecated since 8.5", "F": "Call to undefined method X::f()"}
    try:
        with tempfile.TemporaryDirectory() as fx, contextlib.redirect_stderr(io.StringIO()):
            sd = os.path.join(fx, "flaky-scan", "one")
            ns = argparse.Namespace(dir=sd, repo=None, kb=None, strict=False, full=True, parse_cache=False)
            ids = {}
            def write(cases, until="2026-11-20", drop=()):
                rows, n = {"runs.jsonl": [], "allruns.jsonl": [], "failures.jsonl": []}, 0
                for b, runs in cases.items():
                    for x, (day, sigs) in enumerate(runs):
                        n += 1
                        rid = ids.setdefault((b, x), len(ids) + 100)
                        row = {"run_id": rid, "branch": b, "workflow": "ci.yml", "sha": f"s{rid}", "date": f"2026-11-{day}", "event": "push",
                               "conclusion": "failure" if sigs else "success"}
                        rows["allruns.jsonl"].append(dict(row, created_at=f"2026-11-{day}T10:{x:02}:00Z", run_attempt=1))
                        if sigs:
                            rows["runs.jsonl"].append(dict(row, failed_job_ids=[rid * 10], parsed_job_ids=[rid * 10]))
                            rows["failures.jsonl"] += [dict(row, job_id=rid * 10, job="Unit", kind="test", section="failure", excerpt=text[s_],
                                                            component=None, key=f"T{s_}::t") for s_ in sigs]
                jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": until, "maintained_branches": [f"b{i}" for i in range(1, 10)],
                                                      "out_of_scope_branches": ["b6"]})
                for f_, x in rows.items():
                    with open(os.path.join(sd, f_), "w", encoding="utf-8") as f:
                        f.writelines(json.dumps(r) + "\n" for r in x)
                load_repo_config(ns)
                cmd_parse(ns)
                cmd_classify(ns)
                return {a["branches"][0]: a for a in alert_states(ns) if a.get("type") == "red-branch"}
            os.makedirs(sd)
            jdump(os.path.join(sd, "manual.json"), {f"TF::t#{sig_of('test', text['F'])}": {"classification_override": "flaky"}})
            got = write(cases)
            a, first = got.get("b1") or {}, ids["b1", 1]
            c["red for a week, on two days, at the last run: b1 alone"] = sorted(got) == ["b1"]
            names = [e.split("::")[0] for e in a.get("entries", [])]
            c["streaks of one branch are one lead, from its first red run"] = (a["sig"], names, a["runs"], a["first_seen"], a["last_seen"]) == (
                f"ci.yml@b1@{first}", ["TA", "TB"], [ids["b1", i] for i in (1, 2, 3)], "2026-11-10", "2026-11-13")
            c["what failed for less long is named apart"] = [e.split("::")[0] for e in a["also"]] == ["TC"]
            c["the last green run before it"] = a["last_green"] == {"run": ids["b1", 0], "date": "2026-11-01"}
            c["open, and counted"] = a["state"] == "open" and pipe_counts(ns)["alerts"] == 1
            before = open(outp(ns, "backlog.json"), encoding="utf-8").read()

            def alerts(**k):
                out = io.StringIO()
                try:
                    with contextlib.redirect_stdout(out):
                        cmd_alerts(argparse.Namespace(**{**vars(ns), "all": False, "close": None, "why": None, "by": None, "final": False, **k}))
                    return out.getvalue()
                except SystemExit:
                    return None

            def cause(slug, **k):
                try:
                    cmd_cause(argparse.Namespace(**{**vars(ns), "slug": slug, **dict.fromkeys(("title", "mechanism", "evidence", "fix_idea", "board", "ticket",
                                                    "actionable", "by", "why", "lead")), **k}))
                    return True
                except SystemExit:
                    return False

            def cards():
                cmd_candidates(ns)
                return [g for g in jload(outp(ns, "candidates", "groups.json")) if g["type"] == "branch"]
            c["the list says since when, and the last green run"] = "red since 2026-11-10, last green 2026-11-01" in alerts()
            state = lambda: {x["branches"][0]: x["state"] for x in alert_states(ns) if x.get("type") == "red-branch"}["b1"]
            alerts(close=a["sig"], why="their pull request", by="me")
            done = jload(os.path.join(sd, "alerts.json"))
            def closed(on, until, **k):
                jdump(os.path.join(sd, "alerts.json"), {a["sig"]: dict(done[a["sig"]], on=on, **k)})
                return lead_state(a, {}, jload(os.path.join(sd, "alerts.json")), until)
            c["closed for 14 days, or for good"] = [closed("2026-11-20", d, **k) for d, k in (
                ("2026-11-20", {}), ("2026-12-03", {}), ("2026-12-04", {}), ("2026-12-04", {"final": True}))] == ["closed", "closed", "open", "closed"]
            os.remove(os.path.join(sd, "alerts.json"))
            c["no cause: no card, a brief for the triage"] = cards() == [] and os.path.isfile(outp(ns, "candidates", f"branch--ci.yml-b1-{first}.md"))
            new = {"title": "X::a() is gone", "mechanism": "dep 2.0"}
            c["a cause names a lead that is there, once"] = [cause(*x[:1], **new, **x[1]) for x in (
                ("other", {"lead": "ci.yml@b4@1"}), ("dep-gone", {"lead": f"ci.yml@b1@{ids['b1', 2]}"}), ("twice", {"lead": a["sig"]}))] == [False, True, False]
            c["with a cause: ruled, no longer counted"] = state() == "ruled" and pipe_counts(ns)["alerts"] == 0
            c["no CI verdict on it"] = not cause("dep-gone", actionable="yes", by="me", why="x")
            def joined():
                try:
                    cmd_annotate(argparse.Namespace(**{**vars(ns), **dict.fromkeys(("owner", "notes", "append_notes", "board", "fixed_by", "merged_at", "fix_commit",
                        "accept_suggested", "match_flag", "cleared", "why")), "match": "^TA::t#", "status": "triaged", "override": "flaky", "cause": "dep-gone",
                        "all_sigs": False}))
                    return True
                except SystemExit as ex:
                    return "red branch" not in str(ex)
            c["no entry joins it"] = not joined()
            (g,) = cards()
            c["its card: the lead's entries, red runs counted"] = (g["id"], g["group"], g["entries"], g["failures"], g["repo"], g["lead"]["since"], g["lead"]["red"]) == (
                "dep-gone", ["branch", ""], 2, 3, "o/r", "2026-11-10", True)
            c["its prompt: its own template, nothing left to fill"] = ("Fails every time" in g["prompt"] and "never for `annotate`" in g["prompt"]
                                                                       and f"--dir {g['lead']['brief'].split('/out/')[0]} claim dep-gone" in g["prompt"]
                                                                       and not re.search(r"\{\w+\}", g["prompt"]))
            with open(outp(ns, "candidates", os.path.basename(g["lead"]["brief"])), encoding="utf-8") as f:
                brief = f.read()
            c["its brief: first red, last green, jobs, cause"] = all(x in brief for x in (
                f"first red run | [{first}]", f"last green run | [{ids['b1', 0]}]", f"[{first * 10}](", "`dep-gone`: X::a() is gone", "Failed in the same run", "dep 2.0",
                "- 2026-11-10 to 2026-11-13: `TA::t", "- 2026-11-12 to 2026-11-13: `TB::t"))
            c["the backlog does not move"] = open(outp(ns, "backlog.json"), encoding="utf-8").read() == before
            merged, real = board_merge([sd])
            scans = {"one": {"repo": "o/r"}}
            pick = branch_picks(scans, merged)
            c["next: in a list of its own, a stack or not"] = (
                [(x["cause"], x["stack"], x["branch"]) for x in pick] == [("one/dep-gone", "", "b1")] and next_cards(fx, scans, merged, []) == ([], [], [], [])
                and branch_picks({"one": {"stack": "s"}}, merged)[0]["stack"] == "s" and not branch_picks({"one": {"parked": "later"}}, merged)
                and not branch_picks(scans, merged, ("x/y",)))

            def site(board="", states=None, prs=None, theirs=None):
                merged, _ = board_merge([sd])
                got = site_fix_cards(merged, {"one": load_causes(ns)}, prs or {}, {board: states} if states else {}, theirs)["groups.json"]
                return ["/".join(x["group"]).rstrip("/") + "".join(f" {k}" for k in ("hold", "ended", "other_pr") if x.get(k)) for x in got]
            c["site: unclaimed"] = site() == ["branch"]
            cause("dep-gone", board="fix-7")
            cards()
            ours = {"fix-7": "o/r#7"}
            red = [site("fix-7", st, prs) for st, prs in ((None, None), ("wip", None), ("open", ours), ("draft", ours), ("merged", ours), ("closed", ours),
                                                          ("dropped", None), ("already-fixed", None), ("hold", None), ("already-open", None))]
            folds = [["board/wip"], ["board/wip"], ["board/open"], ["board/draft"], ["board/merged"], ["board/closed"]]
            c["site: one card at each state of its record, while red"] = red == folds + [["branch ended"], ["branch ended"], ["branch hold"], ["branch"]]
            c["site: someone else's pull request on it"] = site("fix-7", "already-open", None, {"fix-7": "o/r#9"}) == ["branch other_pr"]
            older = {"states": {"fix-7": "merged"}}
            write(cases)
            jdump(os.path.join(fx, "flaky-scan", "fix-states.json"), older)
            c["still red once the fix is merged: open again, for another cause"] = (state(), cause("second", **new, lead=a["sig"]), state()) == ("open", True, "ruled")
            c["then two cards: the merged one, and the new cause's"] = (cards(), sorted(site("fix-7", "merged", ours)))[1] == ["board/merged", "branch"]
            with open(outp(ns, "candidates", os.path.basename(g["lead"]["brief"])), encoding="utf-8") as f:
                c["the brief names the cause at work, not the one that ended"] = "| cause | `second`" in f.read()
            causes = jload(os.path.join(sd, "causes.json"))
            jdump(os.path.join(sd, "causes.json"), {k: v for k, v in causes.items() if k != "second"})
            os.remove(os.path.join(fx, "flaky-scan", "fix-states.json"))
            write(dict(cases, b1=cases["b1"] + [("15", "")]))
            cards()
            c["green again: the card still holds what joined on the way"] = [e.split("::")[0] for e in jload(outp(ns, "candidates", "groups.json"))[-1]["members"]] == ["TA", "TB"]
            c["green again: a merged fix keeps its card, one that ended has none"] = [site("fix-7", st, prs) for st, prs in (
                ("merged", ours), ("open", ours), ("wip", None), ("dropped", None), ("hold", None))] == [["board/merged"], ["board/open"], ["board/wip"], [], []]
            cause("dep-gone", board="")
            c["green again and no record: no card"] = cards() == []
            moved = dict(a, runs=[90, *a["runs"]], sig="ci.yml@b1@90")  # an older red run, found by a later scan
            c["the first run moves: the name still holds"] = lead_named(moved, a["sig"]) and not lead_named(dict(moved, branches=["b2"]), a["sig"])
            c["no last day scanned: no lead"] = write(cases, until="") == {}
    finally:
        REPO = repo
        CFG.clear()
        CFG.update(cfg)
    return c


def selftest_regressed():
    """The commit check of a fix on a throwaway clone, whole and shallow: merges of a pull request, the base tip that stands in
    for them, unknown commits; the base commit read from a log; backfill: {check: passed}."""
    import contextlib
    import io
    c, repo, cfg, old = {}, REPO, dict(CFG), dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        os.environ.pop(k, None)
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        with tempfile.TemporaryDirectory() as fx, contextlib.redirect_stderr(io.StringIO()) as err:
            up = os.path.join(fx, "up")
            subprocess.run(["git", "init", "-q", "-b", "8.2", up], check=True)

            def git(*a, at=None, cwd=up):
                env = {**os.environ, **({"GIT_COMMITTER_DATE": at, "GIT_AUTHOR_DATE": at} if at else {})}
                return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *a],
                                      capture_output=True, text=True, check=True, env=env).stdout.strip()

            def commit(title, at, *body):
                git("commit", "-q", "--allow-empty", "-m", title, *(x for b in body for x in ("-m", b)), at=at)
                return git("rev-parse", "HEAD")
            before = commit("start", "2026-11-01T12:00:00Z")
            git("branch", "8.1")
            commit("minor #8 another", "2026-11-05T12:00:00Z", "see #7")
            fix = commit("bug #7 the fix", "2026-11-10T12:00:00Z")
            after = commit("minor #77 later", "2026-11-20T12:00:00Z", "follows #7")
            git("checkout", "-q", "-b", "feat", before)
            head = commit("a pull request", "2026-11-02T12:00:00Z")
            git("checkout", "-q", "8.2")
            whole, shallow = Git(up), os.path.join(fx, "shallow")
            subprocess.run(["git", "clone", "-q", "--depth", "1", "--no-single-branch", f"file://{up}", shallow], check=True)
            shallow = Git(shallow)
            c["a shallow clone is known, and its no is a don't know"] = (
                whole.shallow, shallow.shallow, whole.is_ancestor(fix, head), shallow.is_ancestor(head, after)) == (False, True, False, None)
            deep = os.path.join(fx, "deep")  # shallow, but it holds the merge-base of these two: only the guard says no
            subprocess.run(["git", "clone", "-q", "--depth", "2", "--no-single-branch", f"file://{up}", deep], check=True)
            c["rule T is off on a shallow clone"] = (Git(deep).merge_base("origin/8.2", fix) == fix and
                                                     Git(deep).fork_point(fix, after) == (None, None))

            def occ(rid, sha, base=None):
                return {"run_id": rid, "job_id": rid * 10, "sha": sha[:10], "branch": "me:feat" if base else "8.2", "date": "2026-11-20",
                        "event": "pull_request" if base else "push",
                        **({"base": base} if base else {})}

            def check(o, g=whole, was=(), created="", onto=""):
                unsure = set()
                got = fix_check({"fixed_by": {"commits": {"8.2": fix[:11]}}, "occurrences": [o]}, g, {"regressed_runs": list(was)}, "",
                                {o["run_id"]: created}, {o["run_id"]: onto}, unsure)
                return got["regressed_runs"], len(unsure)
            c["a push: its commit decides"] = (check(occ(1, after)), check(occ(1, before), was=[1])) == (([1], 0), ([], 0))
            c["a pull request: the base commit it was tested with decides"] = (
                check(occ(1, head, "8.2"), onto=after[:10]), check(occ(1, head, "8.2"), onto=before[:10], was=[1]),
                check(occ(1, "f" * 10, "8.2"), onto=after[:10]), check(occ(1, "f" * 10, "8.2"), onto=before[:10])) == (
                ([1], 0), ([], 0), ([1], 0), ([], 0))
            c["no such commit on file: the tip of the base when the run started, unknown near the merge"] = [
                check(occ(1, head, "8.2"), created=f"2026-11-10T{t}Z") for t in ("11:20:00", "11:45:00", "13:45:00", "14:15:00")] == [
                ([], 0), ([], 1), ([], 1), ([1], 0)]
            c["no start time, or an unknown base branch: unknown"] = (
                check(occ(1, head, "8.2")), check(occ(1, head, "9.9"), created="2026-11-20T12:00:00Z")) == (([], 1), ([], 1))
            c["a recorded fix commit the clone does not know is named, with its entries"] = unknown_fix_commits(
                {"A::t#1": {"fixed_by": {"commits": {"8.2": fix[:11], "8.1": "f" * 11}}}, "B::t#1": {"fixed_by": {"commits": {"8.1": "f" * 11}}},
                 "C::t#1": {"fixed_by": {"pr": 7}}, "D::t#1": {}}, whole) == {("8.1", "f" * 11): ["A::t#1", "B::t#1"]}
            gone = {"commits": {"8.2": fix[:11]}, "cleared": {"8.2": {"until": "2026-11-20", "why": "w"}}}
            c["cleared: not a regression up to that day, with a clone or from the file"] = [
                fix_check({"fixed_by": gone, "occurrences": [dict(occ(1, after)), dict(occ(2, after), date="2026-11-21")]}, g,
                          {"regressed_runs": [1, 2]})["regressed_runs"] for g in (whole, None)] == [[2], [2]]
            mr = dict(occ(1, head, "8.2"), event="merge_request_event")
            c["a GitLab merge request: its head decides, the tip of its target says nothing"] = check(mr, created="2026-11-20T12:00:00Z") == ([], 0)
            lost = {k: v for k, v in occ(1, head, "8.2").items() if k != "base"}  # a pull request whose base was not found
            c["a pull request with no base on file: the commit tested decides, else unknown"] = [
                fix_check({"fixed_by": {"commits": {"5.4": fix[:11]}}, "occurrences": [lost]}, whole, {}, "", {}, {1: x}, u)["regressed_runs"] + [len(u)]
                for x, u in ((after[:10], set()), ("", set()))] == [[1, 0], [1]]
            c["unknown keeps the regression on file, counted only when there is none"] = (
                check(occ(1, before), shallow, was=[1]), check(occ(1, before), shallow), check(occ(1, "f" * 10), was=[1])) == (
                ([1], 0), ([], 1), ([1], 0))

            # ---- parse: the base commit, from the log to runs.jsonl, through the parse cache
            sd = os.path.join(fx, "sd")
            jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": "2026-11-20", "events": ["pull_request"]})
            ns = argparse.Namespace(dir=sd, repo=None, kb=None, strict=False, full=False)
            load_repo_config(ns)
            log = lambda h, b: f"2026-11-20T12:00:00.0Z HEAD is now at 1a2b3c4 Merge {h} into {b}\nThere was 1 failure:\n\n1) A\\B::t\nboom\n"
            for rid, h, event in ((1, head, "pull_request"), (2, "e" * 40, "pull_request"), (3, head, "push")):
                jdump(os.path.join(sd, "cache", "runs", f"{rid}.json"), {
                    "id": rid, "branch": "me:feat", "base": "8.2", "event": event, "workflow": "u.yml", "sha": head[:10],
                    "created_at": "2026-11-20T12:00:00Z", "conclusion": "failure"})
                save_job(ns, rid, rid * 10, "Unit", log(h, after), full=True)

            def stored():
                return {r: x.get("onto") for r, x in load_ledger(ns).items()}
            cmd_parse(ns)
            c["parse: of a pull request only, and of its own head"] = stored() == {1: after[:10], 2: None, 3: None}
            kept = os.path.join(sd, "cache", "parse", "10.json")
            jdump(kept, {k: v for k, v in jload(kept).items() if k != "onto"})
            rows = [{k: v for k, v in r.items() if k != "onto"} for r in load_ledger(ns).values()]
            with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r) + "\n" for r in rows)
            cmd_parse(ns)
            c["parse: a cache entry of before is completed, its log not parsed again"] = (
                stored()[1], jload(kept).get("onto"), ns.reparsed) == (after[:10], after[:10], 0)
            os.remove(os.path.join(sd, "cache", "jobs", "10.json"))
            cmd_parse(ns)
            c["parse: a run no longer in the cache keeps it"] = stored()[1] == after[:10]
            ns.repo = up
            eid = f"A\\B::t#{sig_of('test', 'boom')}"

            def state(**fb):
                jdump(os.path.join(sd, "manual.json"), {eid: {"status": "fixed", "classification_override": "flaky", "fixed_by": fb}})
                err.truncate(0)
                cmd_classify(ns)
                return jload(outp(ns, "backlog.json"))[eid]["status"]
            c["classify: the merge makes it regressed"] = state(pr=7, commits={"8.2": fix[:11]}) == "regressed"
            c["classify: a fix with no commit is counted"] = state(pr=7) == "fixed" and "1 fixed entries name no commit" in err.getvalue()

            state(pr=7, commits={"8.2": fix[:11]})
            cmd_annotate(argparse.Namespace(**vars(ns), match="B::t", all_sigs=False, status="fixed", owner=None, override=None, notes=None,
                                            append_notes=None, board=None, cause=None, fixed_by=None, merged_at=None, fix_commit=None,
                                            cleared="8.2=2026-11-20", why="a heap error"))
            now = jload(os.path.join(sd, "manual.json"))[eid]
            cmd_classify(ns)
            c["annotate --cleared on a regressed entry: fixed again, and it stays"] = (
                now["status"], "regressed_runs" in now, jload(outp(ns, "backlog.json"))[eid]["status"]) == ("fixed", False, "fixed")

            # ---- backfill
            git("remote", "add", "origin", up)
            git("checkout", "-q", "8.1")
            git("commit", "-q", "--allow-empty", "-m", "bug #9 on 8.1", "-m", "replaces #7", at="2026-11-09T12:00:00Z")
            git("fetch", "-q", "origin")

            def backfill(notes="", from_notes=False, **fb):
                jdump(os.path.join(sd, "manual.json"), {eid: {"status": "fixed", "notes": notes, "fixed_by": fb}})
                cmd_backfill(argparse.Namespace(**vars(ns), branches=[], remote="origin", refresh=False, from_notes=from_notes))
                return jload(os.path.join(sd, "manual.json"))[eid].get("fixed_by", {})
            day = "2026-11-10T09:00:00Z"
            c["backfill: from the pull request on file, by the title, not a message on a lower branch, the other fields kept"] = backfill(
                "fixed by #77", pr=7, merged_at=day, commits={}) == {"pr": 7, "merged_at": day, "commits": {"8.2": fix[:11]}}
            c["backfill: a branch where nothing failed counts too"] = list(backfill(pr=9)["commits"]) == ["8.1"]
            c["backfill: from a note on demand only"] = (backfill("fixed by #7"), backfill("fixed by #7", True).get("commits")) == ({}, {"8.2": fix[:11]})
            c["backfill: a commit far from the merge on file is refused"] = "commits" not in backfill(pr=7, merged_at="2026-11-01")
    finally:
        os.environ.clear()
        os.environ.update(old)
        globals()["REPO"] = repo
        apply_parser_config(cfg)
    return c


def selftest_on_file():
    """What `annotate --cause` and `cause --mechanism` show of what is on file, and the confidence of a mechanism: {check: passed}."""
    import contextlib
    import io
    c, repo, cfg = {}, REPO, dict(CFG)
    try:
        with tempfile.TemporaryDirectory() as fx:
            for d, r in (("push", "o/r"), ("pr", "O/R"), ("other", "o/s")):
                jdump(os.path.join(fx, d, "scan.json"), {"repo": r, "until": "2026-11-20"})
            ns = argparse.Namespace(dir=os.path.join(fx, "pr"), repo=None, kb=None)
            load_repo_config(ns)

            def entry(key, excerpt, *jobs, sig="s1"):
                return {"key": key, "sig": sig, "occurrences": [{"job": j, "excerpt": excerpt} for j in jobs]}

            def said(e, slug="new"):
                return "\n".join(on_file(ns, [e] if isinstance(e, dict) else e, slug))
            jdump(os.path.join(fx, "pr", "manual.json"), {"A\\B::t@x#s1": {"notes": "own"}, "A\\B::other#s1": {"cause": "old", "notes": "not this test"},
                                                          "A\\C::t#s1": {"cause": "old"}, "A\\B::u#s2": {"cause": "old"}})
            jdump(os.path.join(fx, "push", "manual.json"), {"A\\B::t#s9": {"notes": "x" * 600 + "end"}, "A\\B::v#s1": {"board": "fix-3"}})
            jdump(os.path.join(fx, "other", "manual.json"), {"A\\B::t#s1": {"notes": "another repository"}})
            jdump(os.path.join(fx, "pr", "causes.json"), {"mine": {"board": "fix-3"}, "old": {}})
            got = said(entry("A\\B::t", "boom", "unit (8.4)", "unit (8.4, low-deps)"))
            c["notes of the test: any data set, message or directory of the repository, the end of a long one"] = (
                "note, pr, A\\B::t@x#s1: own" in got and "note, push, A\\B::t#s9: … x" in got and got.count("note, ") == 2 and got.endswith("end"))
            c["same class and message under another cause or record, not another class or message"] = (
                "pr: cause old, 1 entry, e.g. A\\B::other" in got and "push: record fix-3, 1 entry, e.g. A\\B::v" in got)
            c["not under the same cause, nor the record that holds it"] = (
                "cause old" not in said(entry("A\\B::t", "x", "u"), "old") and "fix-3" not in said(entry("A\\B::t", "x", "u"), "mine"))
            jdump(os.path.join(fx, "other", "causes.json"), {"held": {"board": "fix-8"}})
            jdump(os.path.join(fx, "other", "manual.json"), {**{f"N::t@{i}#s1": {"notes": f"n{i // 2}", "cause": "held"} for i in range(40)}})
            there = on_file(argparse.Namespace(dir=os.path.join(fx, "other")), [entry("N::t", "x", "u")], "new")
            c["one text once, a few notes, and the record that the cause holds"] = (
                sum(x.startswith("note, ") for x in there), "and 1 more: n0" in there[1], there[-1][:13], "cause held, record fix-8, 40 entries" in there[0]) == (
                ON_FILE_NOTES, True, "14 more notes", True)
            c["dependency jobs only when all are"] = "other dependency versions" not in got and all(
                "other dependency versions" in said(entry("Z::t", "boom", *j)) for j in (
                    ("unit (8.4, low-deps)", "unit (8.4, high-deps)"), ("PHP 8.2 - prefer-lowest",), ("Lowest dependencies",), ("php (8.4, lowest)",)))
            c["a lowest PHP or browser is no dependency job"] = said(entry("Z::t", "boom", "x86 / minimal-exts / lowest-php")) + said(
                entry("Z::t", "boom", "e2e (chrome-lowest)")) == ""
            off = lambda a, b: entry("Z::t", f"Failed asserting that {a} matches expected {b}.", "u")
            c["timestamps off by whole minutes, the others counted apart"] = (
                "exactly 3600 s (2 failures), of 3 compared" in said([off(1793514789, 1793511189), off(1793511189, 1793514789), off(1793137177, 1793137173)])
                and "the others (1)" in said([off(1793514789, 1793511189), off(1793137177, 1793137173)]))
            c["no remark on a few seconds, nor on other numbers"] = said([off(1793137177, 1793137173), off(7200, 3600), off("1793514789.5", 1793511189)]) == ""

            # ---- the commands: they print, never refuse; the confidence follows its mechanism
            def cause(**kw):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    cmd_cause(argparse.Namespace(**{**vars(ns), **dict.fromkeys(("title", "mechanism", "evidence", "fix_idea", "board", "ticket",
                                                                                 "actionable", "by", "why", "lead", "confidence")), "slug": "c1", **kw}))
                return jload(os.path.join(fx, "pr", "causes.json"))["c1"]["confidence"], err.getvalue()
            first = cause(title="T", mechanism="M")
            c["a mechanism with no confidence is asked for one"] = first[0] == "" and "--confidence read|likely|guess" in first[1]
            c["set, kept by an edit, dropped with its mechanism"] = [cause(**kw)[0] for kw in (
                {"confidence": "likely"}, {"fix_idea": "F"}, {"mechanism": "M"}, {"mechanism": "N"}, {"mechanism": "O", "confidence": "read"})] == [
                "likely", "likely", "likely", "", "read"]
            card = {"id": "c1", "title": "T", "mechanism": "N", "fix_idea": "", "evidence": [], "members": [], "entries": 1, "failures": 2, "ticket": "",
                    "type": "flaky"}
            template, notes = fixer_template()
            prompt = lambda **kw: card_prompt(dict(card, **kw), "o/r", "d", template, notes)
            c["the fixer's prompt says it"] = "to confirm, a guess of its author" in prompt(confidence="guess") and "to confirm): N" in prompt()
            row = {"run_id": 1, "branch": "me:x", "workflow": "u.yml", "event": "pull_request", "sha": "s", "date": "2026-11-10"}
            with open(os.path.join(fx, "pr", "runs.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            put_failures(ns, [dict(row, job_id=10, job="low-deps", key="A\\B::t", kind="test", section="failure", excerpt="boom", component=None,
                                     sig=sig_of("test", "boom"))])
            with contextlib.redirect_stderr(io.StringIO()) as err:
                cmd_annotate(argparse.Namespace(**vars(ns), **dict.fromkeys(("owner", "notes", "append_notes", "board", "fixed_by", "merged_at", "fix_commit")),
                                                match="B::t#", all_sigs=False, status="triaged", override="flaky", cause="c1"))
            c["annotate --cause prints it, and does its work"] = "note, pr, " in err.getvalue() and "cause=c1" in err.getvalue()
            other = "A\\B::t@z#" + sig_of("test", "boom")
            put_failures(ns, load_failures(ns) + [dict(row, job_id=10, job="low-deps", key="A\\B::t@z", kind="test", section="failure",
                                                         excerpt="boom", component=None, sig=sig_of("test", "boom"))])
            jdump(os.path.join(fx, "pr", "manual.json"), {**{f"A\\B::t@{i}#s7": {"notes": f"n{i}"} for i in range(8)}, other: {"notes": "the old note"}})
            with contextlib.redirect_stderr(io.StringIO()) as err:
                cmd_annotate(argparse.Namespace(**vars(ns), **dict.fromkeys(("owner", "append_notes", "board", "fixed_by", "merged_at", "fix_commit")),
                                                match="B::t[@#]", all_sigs=True, status="triaged", override="flaky", cause="c1", notes="the new note"))
            c["--all-sigs: once, the notes of before, the entries' own first"] = (
                err.getvalue().count("on file, to compare"), "the old note" in err.getvalue(), "the new note" in err.getvalue(),
                jload(os.path.join(fx, "pr", "manual.json"))[other]["notes"]) == (1, True, False, "the new note")
            c["cause --mechanism prints it for its members"] = "every failure is in a job" in cause(mechanism="P", confidence="read")[1]
    finally:
        globals()["REPO"] = repo
        apply_parser_config(cfg)
    return c


def selftest_upstream_changes():
    """`upstream-changes` on a throwaway clone: {check: passed}."""
    import contextlib
    import io
    c, repo, cfg, old = {}, REPO, dict(CFG), dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        os.environ.pop(k, None)
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    body = "class T extends B\n{{\n    private $x;\n\n    #[Group('{a}')]\n    public function testA()\n    {{\n        if (1) {{\n        }}\n        wait({n});\n    }}\n\n" \
           "    public function testAB()\n    {{\n        wait({m});\n    }}\n}}\n"
    try:
        with tempfile.TemporaryDirectory() as fx, contextlib.redirect_stderr(io.StringIO()):
            up, sd = os.path.join(fx, "up"), os.path.join(fx, "sd")
            subprocess.run(["git", "init", "-q", "-b", "1.x", up], check=True)

            def git(*a, at="2026-11-01T12:00:00Z"):
                return subprocess.run(["git", "-C", up, "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *a],
                                      capture_output=True, text=True, check=True,
                                      env={**os.environ, "GIT_COMMITTER_DATE": at, "GIT_AUTHOR_DATE": at}).stdout.strip()

            def commit(title, at, files):
                for f, text in files.items():
                    os.makedirs(os.path.dirname(os.path.join(up, f)), exist_ok=True)
                    with open(os.path.join(up, f), "w", encoding="utf-8") as fh:
                        fh.write(text)
                git("add", "-A")
                git("commit", "-q", "-m", title, at=at)
                return git("rev-parse", "HEAD")
            own, base = "src/P/T.php", "src/P/Base.php"
            text = lambda n=1, m=1, a="x": body.format(n=n, m=m, a=a)
            start = commit("start", "2026-11-01T12:00:00Z", {own: text(), base: "abstract class B\n{\n    public function testInherited()\n    {\n        a();\n    }\n}\n"})
            commit("another test of the file", "2026-11-12T12:00:00Z", {own: text(m=2)})
            fix = commit("a longer wait, no pull request", "2026-11-14T12:00:00Z", {own: text(n=9, m=2)})
            git("branch", "2.x")
            c["the method's source: attributes in, the next method and indentation out"] = php_method(text(), "testA") == (
                "#[Group('x')]\npublic function testA()\n{\nif (1) {\n}\nwait(1);\n}") and php_method(text(), "testZ") is None

            def found(sha, key="P\\T::testA@set", day="2026-11-10", then=(), branch="1.x", scope=(), **m):  # then: a second failure, (sha, day)
                git("fetch", "-q", up, "+refs/heads/*:refs/remotes/upstream/*")
                rows = [{"run_id": n, "branch": branch, "workflow": "u.yml", "event": "push", "sha": x[:10], "date": d}
                        for n, (x, d) in enumerate([(sha, day), *([then] if then else [])], 1)]
                jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": "2026-11-20", "out_of_scope_branches": list(scope)})
                jdump(os.path.join(sd, "causes.json"), {"c": {"title": "T", "mechanism": "M"}})
                ns = argparse.Namespace(dir=sd, repo=up, kb=None, remote="upstream")
                load_repo_config(ns)
                with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
                    f.writelines(json.dumps(x) + "\n" for x in rows)
                put_failures(ns, [dict(x, job_id=x["run_id"] * 10, job="U", key=key, kind="test", section="failure", excerpt="boom", component=None,
                                         sig=sig_of("test", "boom")) for x in rows])
                jdump(os.path.join(sd, "manual.json"), {f"{key}#{sig_of('test', 'boom')}": {
                    "status": "triaged", "classification_override": "flaky", "cause": "c", **m}})
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    cmd_upstream_changes(ns)
                return out.getvalue()
            got = found(start)
            c["the commit that changed the method, once"] = got.count("\n") == 1 and f"1.x {fix[:11]} 2026-11-14 a longer wait" in got
            c["it failed before and with the change: nothing; before twice: shown"] = (
                found(start, then=(fix, "2026-11-15")), fix[:11] in found(start, then=(start, "2026-11-15"))) == ("", True)
            c["it failed later on an unknown commit: nothing; before: shown"] = (
                found(start, then=("f" * 40, "2026-11-15")), fix[:11] in found(start, then=("f" * 40, "2026-11-11"))) == ("", True)
            c["a commit that the notes name was read: nothing"] = found(start, notes=f"read {fix[:9]}: not the fix") == ""
            c["a change of before the first failure: nothing"] = found(start, day="2026-11-16") == ""
            c["an entry that is fixed, or has no cause: nothing"] = (found(start, status="fixed"), found(start, cause="")) == ("", "")
            commit("the base class", "2026-11-16T12:00:00Z", {base: "abstract class B\n{\n    public function testInherited()\n    {\n        b();\n    }\n}\n"})
            c["an inherited test: the file that defines it"] = "the base class" in found(start, "P\\T::testInherited")
            commit("the group", "2026-11-17T12:00:00Z", {own: text(n=9, m=2, a="slow")})
            c["a changed attribute counts"] = "the group" in found(start)
            git("checkout", "-q", "2.x")
            git("merge", "-q", "--no-ff", "-m", "Merge 1.x into 2.x", "1.x", at="2026-11-18T12:00:00Z")
            only = commit("on 2.x only", "2026-11-19T12:00:00Z", {own: text(n=12, m=2, a="slow")})
            got = found(start)
            c["a fix on a higher branch only is listed too, a merge from a lower one is not"] = f"2.x {only[:11]}" in got and "Merge 1.x" not in got
            got = found(start, branch="2.x", scope=["1.x"])
            c["a fix of an out-of-scope branch, by its own title"] = f"1.x {fix[:11]}" in got and "Merge 1.x" not in got
            late = commit("merged up late", "2026-11-19T12:30:00Z", {own: text(n=12, m=2, a="slow")[:-2] + "\n    public function testInherited()\n    {\n"
                          "        parent::testInherited();\n    }\n}\n"})
            c["an override added to an inherited test"] = late[:11] in found(start, "P\\T::testInherited")
            git("checkout", "-q", "1.x")
            low = commit("on 1.x, before the failure on 2.x", "2026-11-20T12:00:00Z", {base: "abstract class B\n{\n    public function testInherited()\n    {\n        c();\n    }\n}\n"})
            git("checkout", "-q", "2.x")
            git("merge", "-q", "--no-ff", "-m", "Merge 1.x into 2.x, late", "1.x", at="2026-11-22T12:00:00Z")
            got = found(only, "P\\B::testInherited", day="2026-11-21", branch="2.x")
            c["a fix made before the first failure and merged up after it: the merge"] = "Merge 1.x into 2.x, late" in got and low[:11] not in got
            blob = lambda rev, f: os.path.join(up, ".git", "objects", (x := git("rev-parse", f"{rev}:{f}"))[:2], x[2:])

            def without(path, *a, **kw):  # what the command says when an object of the clone is missing
                os.rename(path, path + ".away")
                try:
                    return "printed: " + found(*a, **kw)
                except SystemExit as e:
                    return str(e)
                finally:
                    os.rename(path + ".away", path)
            c["an old content git cannot read: it stops, and says so"] = "git show failed, so nothing" in without(blob(f"{fix}^1", own), start)
            c["a content of the tip git cannot read: the same"] = "git grep failed, so nothing" in without(blob("2.x", own), start)
            tree = git("rev-parse", f"{fix}^{{tree}}")
            c["a tree git cannot read: the same"] = "git log failed, so nothing" in without(os.path.join(up, ".git", "objects", tree[:2], tree[2:]), start)
            broken = os.path.join(up, ".git", "refs", "remotes", "upstream", "3.x")
            with open(broken, "w", encoding="utf-8"):
                pass
            try:
                Git(up).must("for-each-ref", "refs/remotes/upstream")
                c["a broken branch: the same"] = False
            except SystemExit as e:
                c["a broken branch: the same"] = "ignoring broken ref" in str(e)
            os.remove(broken)
            c["a grep that finds nothing is no error"] = Git(up).must("grep", "-E", "no such text", "upstream/1.x", none=1) == ""
            c["nor is a root commit, whose tests have no version before it"] = found(start, day="2026-10-20") != ""
            git("checkout", "-q", "1.x")
            odd = commit("a name git would quote", "2026-11-21T12:00:00Z", {"src/\u00e9/OddTest.php": "class OddTest\n{\n    public function testOdd()\n    {\n        a();\n    }\n}\n"})
            odd2 = commit("its fix", "2026-11-22T12:00:00Z", {"src/\u00e9/OddTest.php": "class OddTest\n{\n    public function testOdd()\n    {\n        b();\n    }\n}\n"})
            git("config", "color.ui", "always")
            c["a path that is not ASCII, colours always on"] = odd2[:11] in found(odd, "P\\OddTest::testOdd", day="2026-11-21")
            git("config", "--unset", "color.ui")
            git("checkout", "-q", "2.x")
            c["a file that a commit does not have is no error"] = (Git(up).content(start, "src/P/None.php"), Git(up).content(start, own)[:7]) == (None, "class T")
            git("mv", own, "src/P/Moved.php")
            moved = commit("moved", "2026-11-23T13:00:00Z", {"src/P/x.php": "<?php\n"})
            c["a file that moved with the test unchanged: nothing"] = moved[:11] not in found(start)
            c["braces in a heredoc, a method of one line, an abstract one"] = [php_method(x, "a") for x in (
                "  function a()\n  {\n    $x = <<<EOT\n  }\n    EOT;\n    b();\n  }\n  }\n", "  function a() { b(); }\n  c();\n  }\n",
                "  abstract function a();\n\n  function b()\n  {\n  }\n")] == [
                "function a()\n{\n$x = <<<EOT\n}\nEOT;\nb();\n}", "function a() { b(); }", "abstract function a();"]
    finally:
        os.environ.clear()
        os.environ.update(old)
        globals()["REPO"] = repo
        apply_parser_config(cfg)
    return c


def selftest_wontfix_repeats():
    """A `wontfix` that keeps failing is an alert, and classify leaves the parser settings alone: {check: passed}."""
    global REPO
    import contextlib
    import io
    c, repo, cfg = {}, REPO, dict(CFG)
    today = time.strftime("%Y-%m-%d", time.gmtime())
    try:
        with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()) as err:
            ns = argparse.Namespace(dir=sd, repo=None, kb=None, strict=False, full=True, parse_cache=False)
            jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": "2026-11-20", "maintained_branches": ["dev"]})
            runs = [(n, f"2026-11-{day:02}") for n, day in enumerate((3, 10, 10, 11, 12, 13), 1)]
            with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps({"run_id": n, "branch": "dev", "workflow": "u.yml", "sha": f"s{n}", "date": day, "event": "push",
                                         "conclusion": "failure", "failed_job_ids": [n * 10], "parsed_job_ids": [n * 10]}) + "\n"
                             for n, day in runs)
            with open(os.path.join(sd, "failures.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps({"key": "A::t", "kind": "test", "section": "failure", "component": None, "excerpt": "slow",
                                         "job_id": n * 10, "run_id": n, "job": "Unit", "branch": "dev", "workflow": "u.yml", "sha": f"s{n}",
                                         "date": day, "event": "push"}) + "\n" for n, day in runs)
            load_repo_config(ns)
            before = json.dumps(CFG, sort_keys=True)
            cmd_parse(ns)
            cmd_classify(ns)
            c["maintained_branches is in the parser settings from the load on: the parse cache's key does not change"] = (
                CFG["maintained_branches_regex"] == "^(dev)$" and json.dumps(CFG, sort_keys=True) == before)
            eid = f"A::t#{sig_of('test', 'slow')}"

            def rule(**m):
                jdump(os.path.join(sd, "manual.json"), {eid: {"classification_override": "flaky", "status": "wontfix", **m}})
                return [(a["id"], a["runs"], a["last_seen"]) for a in wontfix_repeats(jload(outp(ensured(), "backlog.json")))]

            def ensured():
                ensure_out(ns)
                return ns
            c["3 runs on a later day: an alert, counted"] = (rule(ruled_on="2026-11-10"), pipe_counts(ns)["alerts"]) == (
                [(eid, [4, 5, 6], "2026-11-13")], 1)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cmd_alerts(argparse.Namespace(**vars(ns), all=False, close=None, why=None, by=None))
            c["`alerts` lists it, and says what to do"] = eid in out.getvalue() and "lift the verdict" in err.getvalue()
            c["2 runs, no day, a recorded fix, another status or a real one: none"] = [rule(**m) for m in (
                {"ruled_on": "2026-11-11"}, {}, {"ruled_on": "2026-11-01", "fixed_by": {"pr": 1}},
                {"ruled_on": "2026-11-01", "status": "triaged"}, {"ruled_on": "2026-11-01", "classification_override": "real"})] == [[]] * 5
            c["class infra too, by override"] = len(rule(ruled_on="2026-11-10", classification_override="infra")) == 1
            rows = load_failures(ns)

            def of_kind(kind, key, **m):  # the same failures as entries of `kind`, ruled `m`
                put_failures(ns, [{**r, "kind": kind, "key": key, "section": kind, "excerpt": "x", "sig": sig_of(kind, "x")} for r in rows])
                eid_ = f"{key}#{sig_of(kind, 'x')}"
                jdump(os.path.join(sd, "manual.json"), {eid_: m} if m else {})
                e = jload(outp(ensured(), "backlog.json"))
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    cmd_alerts(argparse.Namespace(**vars(ns), all=False, close=None, why=None, by=None))
                return len(wontfix_repeats(e)), pipe_counts(ns)["alerts"], f"| {eid_} |" in out.getvalue()
            ruled = {"status": "wontfix", "ruled_on": "2026-11-10"}
            c["a job that names no test, and an infrastructure entry: the same alert"] = [
                of_kind(k, key, **ruled) for k, key in (("unattributed", "UNATTRIBUTED Unit"), ("infra", "INFRA x"))] == [(1, 1, True)] * 2
            c["a new infrastructure entry is counted and listed until it has a verdict"] = [of_kind("infra", "INFRA x", **m) for m in (
                {}, {"notes": "n"}, {"status": "triaged", "cause": "c"}, {"status": "not-flaky"},
                {"classification_override": "infra"})] == [(0, 1, True)] * 2 + [(0, 0, False)] * 3
            jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": "2026-11-20", "maintained_branches": ["dev"], "out_of_scope_branches": ["dev"]})
            c["nor one that failed on out-of-scope branches only"] = of_kind("infra", "INFRA x") == (0, 0, False)
            jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", "until": "2026-11-20", "maintained_branches": ["dev"]})
            c["not a new job that names no test: its group on the site shows it"] = of_kind("unattributed", "UNATTRIBUTED Unit") == (0, 0, False)
            put_failures(ns, rows)
            rule(ruled_on="2026-11-01")

            def annotate(status):
                cmd_annotate(argparse.Namespace(**vars(ns), match="A::t", all_sigs=False, status=status, owner=None, override=None, notes=None,
                                                append_notes=None, board=None, cause=None, fixed_by=None, merged_at=None, fix_commit=None))
                return jload(os.path.join(sd, "manual.json"))[eid].get("ruled_on")
            c["ruled once more: today's day, no alert; another status: no day"] = (
                annotate("wontfix"), pipe_counts(ns)["alerts"], annotate("not-flaky")) == (today, 0, None)
    finally:
        REPO = repo
        apply_parser_config(cfg)
    return c


def selftest_broken_runs():
    """scan.json broken_run_max_entries: {check: passed}. Limit 2 in repository o/r; one job per run, its keys failed
    there. Runs 1 (fork head), 5 (fork head named 7.4) and 11 (a series branch) are broken; 2 (push on 7.4) and 4 (own
    PR head o:7.4) are on maintained branches; 3 holds A again; S fails in 10 to 13, a series across broken run 11."""
    global REPO
    import contextlib
    import io
    runs = {1: ("x:feat", "ABC"), 2: ("7.4", "DEF"), 3: ("x:feat2", "A"), 4: ("o:7.4", "GHI"), 5: ("x:7.4", "JKL"),
            10: ("x:s", "S"), 11: ("x:s", "SMN"), 12: ("x:s", "S"), 13: ("x:s", "S")}
    c, repo, cfg = {}, REPO, dict(CFG)
    try:
        with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()) as err:
            ns = argparse.Namespace(dir=sd, repo=None, kb=os.path.join(sd, "KB.md"), strict=False, full=False)
            with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f, \
                    open(os.path.join(sd, "allruns.jsonl"), "w", encoding="utf-8") as fa, \
                    open(os.path.join(sd, "failures.jsonl"), "w", encoding="utf-8") as ff:
                for rid, (branch, keys) in runs.items():
                    row = {"run_id": rid, "branch": branch, "workflow": "u.yml", "sha": f"s{rid}", "date": "2026-11-10",
                           "conclusion": "failure", "event": "push" if branch == "7.4" else "pull_request"}
                    f.write(json.dumps(dict(row, failed_job_ids=[rid * 10], parsed_job_ids=[rid * 10])) + "\n")
                    if branch == "x:s":
                        fa.write(json.dumps(dict(row, created_at=f"2026-11-10T{rid}:00:00Z", run_attempt=1)) + "\n")
                    for k in keys:
                        ff.write(json.dumps(dict(row, job_id=rid * 10, job="Unit", key=f"{k}::t", kind="test",
                                                 section="failure", excerpt="boom", component=None)) + "\n")

            def classify_with(**scan):
                jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", **scan})
                load_repo_config(ns)
                cmd_classify(ns)
                bl = jload(os.path.join(sd, "out", "backlog.json"))
                return {e["key"][0]: e for e in bl.values()}, jload(os.path.join(sd, "out", "broken_runs.json"))
            b_id = f"B::t#{sig_of('test', 'boom')}"
            jdump(os.path.join(sd, "manual.json"), {b_id: {"status": "not-flaky", "owner": "t"}})
            cmd_parse(argparse.Namespace(**{**vars(ns), "full": True, "parse_cache": False}))
            bl, br = classify_with(broken_run_max_entries=2)
            c["runs above the limit off maintained branches are broken"] = [r["run_id"] for r in br["runs"]] == [1, 5, 11]
            c["an entry that failed in broken runs only leaves the backlog"] = not set("BCJKLMN") & set(bl)
            c["an entry keeps its occurrences outside broken runs"] = [o["run_id"] for o in bl["A"]["occurrences"]] == [3]
            c["a push on a maintained branch and an own PR head of one stay"] = set("DEFGHI") <= set(bl)
            c["a broken run is no pass between two failures of a series"] = (
                bl["S"]["classification"], [o["run_id"] for o in bl["S"]["occurrences"]]) == ("real", [10, 12, 13])
            c["counts"] = (br["entries_left_out"], br["records_left_out"], br["limit"]) == (7, 9, 2)
            c["a manual.json id left out is no orphan"] = ("no failures.jsonl record" not in err.getvalue()
                                                           and rebuild_diff(sd) == [])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cmd_seen(argparse.Namespace(dir=sd, run=1, job=None, key=None, excerpt=None, occurrences=0))
                cmd_seen(argparse.Namespace(dir=sd, run=None, job=50, key=None, excerpt=None, occurrences=0))
            c["seen names a left-out run, by run and by job"] = (out.getvalue().count("left out of the backlog, 3 entries")
                                                                 == 2)
            cmd_candidates(ns)
            with open(os.path.join(sd, "out", "candidates", "README.md"), encoding="utf-8") as f:
                c["the candidates README counts them"] = "Left out of the backlog: 3 runs" in f.read()
            bl, br = classify_with(broken_run_max_entries=0)
            c["0 turns it off"] = set("BCJKLMN") <= set(bl) and br["runs"] == []
            bl, br = classify_with()
            c["absent: the default limit"] = br["limit"] == BROKEN_RUN_MAX_ENTRIES and br["runs"] == []
            rule = {"message": "^boom$", "branch": "x:feat", "label": "no ext"}
            bl, br = classify_with(broken_run_max_entries=2, known_breakages=[rule])
            b = bl.get("B", {})  # keyed on the first letter: `BREAKAGE no ext`
            c["a known breakage by message gives one entry, on its branch only"] = (
                b.get("key"), b.get("classification"), len(b.get("occurrences", []))) == ("BREAKAGE no ext", "real", 1) and "C" not in bl
            c["the run it explains is no longer broken"] = [r["run_id"] for r in br["runs"]] == [5, 11]
            bl, br = classify_with(known_breakages=[dict(rule, message="bang")])
            c["another message is not taken"] = set("ABC") <= set(bl) and bl["B"]["key"] == "B::t"
            day = [r["date"] for r in map(json.loads, open(os.path.join(sd, "runs.jsonl"), encoding="utf-8")) if r["run_id"] == 1][0]
            c["since and until: the day itself is in, the days around are not"] = [classify_with(known_breakages=[dict(rule, **k)])[0]["B"]["key"]
                for k in ({"since": day, "until": day}, {"since": "2099-01-01"}, {"until": "2000-01-01"})] == ["BREAKAGE no ext", "B::t", "B::t"]
            try:
                classify_with(known_breakages=[dict(rule, until="soon")])
                c["a limit that is not a day stops it"] = False
            except SystemExit:
                c["a limit that is not a day stops it"] = True
            # run 1 went green on a re-run: never broken, taken by an infra rule only
            jdump(os.path.join(sd, "manual.json"), {})
            with open(os.path.join(sd, "runs.jsonl"), encoding="utf-8") as f:
                led = [json.loads(ln) for ln in f]
            with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(dict(r, conclusion="success") if r["run_id"] == 1 else r) + "\n" for r in led)
            bl, br = classify_with(broken_run_max_entries=2, known_breakages=[rule])
            c["a run that passed on a re-run is not broken, nor a breakage"] = (
                [r["run_id"] for r in br["runs"]], bl["B"]["key"], bl["B"]["classification"]) == ([5, 11], "B::t", "flaky")
            bl, br = classify_with(broken_run_max_entries=2, known_breakages=[dict(rule, kind="infra")])
            c["an infra rule takes it, class infra"] = (bl["I"]["key"], bl["I"]["classification"]) == ("INFRA no ext", "infra") and "B" not in bl
            try:
                classify_with(known_breakages=[dict(rule, kind="flaky")])
                c["an unknown kind stops it"] = False
            except SystemExit:
                c["an unknown kind stops it"] = True
    finally:
        REPO = repo
        apply_parser_config(cfg)
    return c


def selftest_gitlab():
    """scan.json "gitlab": {check: passed}. A fake server (project g/p) answers the listings, one item a page, and the
    JUnit files. Pipelines: 1 failed on `2.x`, K failed twice in it; 2 green, F failed then passed; 3 green, its failed job
    is allowed to fail; 4 failed on lint only; 5 a child of 6 ("nightly"), B names no test; 7 in a fork, for !9."""
    global REPO
    import contextlib
    import io
    import urllib.error

    import gitlab_source
    c, repo, cfg, saved = {}, REPO, dict(CFG), dict(_GITLAB)
    case = lambda name, inner="", file="/r/a/tests/WidgetTest.php": (
        f'<testcase name="{name.replace(chr(34), "&quot;")}" class="A\\WidgetTest" file="{file}">{inner}</testcase>')
    fail = lambda name, text, tag="failure": case(name, f'<{tag} type="E">A\\WidgetTest::{name}\n{text}\n\na.php:3</{tag}>')
    doc = lambda *cases: '<?xml version="1.0" encoding="UTF-8"?>\n<testsuites><testsuite>' + "".join(cases) + "</testsuite></testsuites>\n"
    try:
        # ---- the JUnit parser
        apply_parser_config({"data_set_in_key": True, "report_root": "^/r/"})
        recs, ok = parse_junit(doc(case("testOk"), fail("testK", "boom 12")) + doc(
            fail('testD with data set "x y"', "TypeError: no", "error"), fail("testD with data set #3", "no\x01pe")))
        c["junit: failure, error, data sets, several documents, a control character"] = ok and [
            (r["key"], r["section"], r["excerpt"], r["component"]) for r in recs] == [
            ("A\\WidgetTest::testK", "failure", "boom 12", "a/tests/WidgetTest.php"),
            ("A\\WidgetTest::testD@x y", "error", "TypeError: no", "a/tests/WidgetTest.php"),
            ("A\\WidgetTest::testD@3", "failure", "nope", "a/tests/WidgetTest.php")]
        js = ('<testcase name="opens the menu" classname="ui.menu"><{0}</testcase>').format
        c["junit: another runner, a stack is no message"] = [(r["key"], r["excerpt"]) for r in parse_junit(doc(
            js('failure message="Timed out">\n  at x.js:1</failure>'), js('error message="">\n  Error\n    at f (/r/x.js:1)</error>')))[0]] == [
            ("ui.menu::opens the menu", "Timed out"), ("ui.menu::opens the menu", "Error at f (/r/x.js:1)")]
        c["junit: a report cut short is not readable"] = parse_junit(doc(fail("testK", "x"))[:-30]) == ([], False)

        apply_parser_config({"infra": [["server is down", "INFRA server"]]})
        c["junit: an outage is one infra record per report, other failures stay"] = [(r["key"], r["kind"]) for r in parse_junit(
            doc(fail("testK", "x" * 300 + " server is down"), fail("testL", "boom"), fail("testM", "server is down")))[0]] == [
            ("INFRA server", "infra"), ("A\\WidgetTest::testL", "test")]
        apply_parser_config({"data_set_in_key": True, "report_root": "^/r/"})

        # ---- a fake server
        gid = lambda kind, n: f"gid://gitlab/Ci::{kind}/{n}"
        art = lambda n, t="JUNIT": {"nodes": [{"fileType": t, "downloadPath": f"/file/{n}"}]}
        def fj(n, name, retried=False, allow=False, report=True):
            return {"id": gid("Build", n), "name": name, "retried": retried, "allowFailure": allow,
                    "artifacts": art(n) if report else {"nodes": []}}
        page = lambda nodes, more=False, cur=None: {"pageInfo": {"hasNextPage": more, "endCursor": cur}, "nodes": nodes}
        def pl(n, status, source, ref, jobs, day="2026-01-02", project="g/p", **kw):
            return {"id": gid("Pipeline", n), "status": status, "source": source, "ref": ref, "sha": f"{n:040d}"[::-1],
                    "createdAt": f"{day}T0{n}:00:00Z", "updatedAt": f"{day}T1{n}:00:00Z", "project": {"fullPath": project},
                    "jobs": page(jobs), **kw}
        top = {k: None for k in ("sourceJob", "mergeRequest", "upstream")}
        pipelines = [
            pl(1, "FAILED", "push", "2.x", [fj(11, "Unit 1/2", True), fj(12, "Unit 1/2"), fj(13, "Lint")], **top),
            pl(2, "SUCCESS", "push", "2.x", [fj(21, "Unit 1/2", True)], **top),
            pl(3, "SUCCESS", "push", "2.x", [fj(31, "Unit next", allow=True)], **top),
            pl(4, "FAILED", "push", "2.x", [fj(41, "Lint")], **top),
            pl(5, "FAILED", "parent_pipeline", "1.5.x", [fj(51, "Browser", True), fj(52, "Browser")], sourceJob={"name": "nightly"},
               mergeRequest=None, upstream={"id": gid("Pipeline", 6), "source": "schedule", "ref": "1.5.x", "mergeRequest": None}),
            pl(8, "RUNNING", "push", "2.x", [], **top)]
        fork = pl(7, "FAILED", "merge_request_event", "2.x", [fj(71, "Unit 2/2", report=False)], project="fork/p", downstream=page([]))
        other = pl(9, "FAILED", "push", "2.x", [fj(91, "Unit 2/2")], project="fork/p", downstream=page([]))
        files = {11: doc(fail("testK", "boom")), 12: doc(fail("testK", "boom")), 21: doc(fail("testF", "slow")),
                 51: doc(case("testOk")), 52: ""}
        passed_jobs, asked, state = {2: ["Unit 1/2"]}, [], {"code": None, "retry_file": 0}

        def opener(req):
            path = req.full_url.split("gl.example.org", 1)[1]
            asked.append(path)
            if state["code"]:
                raise urllib.error.HTTPError(req.full_url, state["code"], "no", {}, None)
            if path.startswith("/file/"):
                return io.BytesIO(gzip.compress(files[int(path[6:])].encode()))
            d = json.loads(req.data)
            v, q = d["variables"], d["query"]
            at = int(v.get("after") or 0)
            one = lambda rows: page(rows[at:at + 1], at + 1 < len(rows), str(at + 1))
            if "statuses: [$status]" in q:
                n = int(v["id"].rsplit("/", 1)[1])
                got = {"pipeline": {"jobs": one([fj(1000 + i, x) for i, x in enumerate(["Other"] + passed_jobs.get(n, []))])}}
            elif "mergeRequests(" in q:
                got = {"mergeRequests": one([{"iid": "8", "targetBranch": "2.x", "pipelines": page([])},
                                             {"iid": "9", "targetBranch": "2.x", "pipelines": page([other], True, "0")}])}
            elif "mergeRequest(iid" in q:
                got = {"mergeRequest": {"pipelines": one([other, fork])}}
            else:
                got = {"pipelines": one([x for x in pipelines if (x["source"], x["status"]) == (v["source"], v["status"])])}
            return io.BytesIO(json.dumps({"data": {"project": got}}).encode())
        now = [0.0]
        def client(**kw):
            _GITLAB.clear()
            _GITLAB["client"] = gitlab_source.Client("gl.example.org", 0.5, opener, lambda: now[0],
                                                     lambda s: now.__setitem__(0, now[0] + s), **kw)
        with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
            root = os.path.join(sd, "scans")
            ns = argparse.Namespace(dir=os.path.join(root, "gl"), repo=None, kb=os.path.join(sd, "KB.md"), strict=False, full=False,
                                    since="2026-01-01", until="2026-01-03", branches=[], skip_branches=[], jobs=1, force=False,
                                    refresh=False, all_runs=False, reruns=False, workflows=[], events=[])
            scan = {"repo": "g/p", "gitlab": {"host": "gl.example.org", "forks": True}, "events": ["push", "schedule", "merge_request_event"],
                    "test_jobs": "Unit|Browser", "since": "2026-01-01", "until": "2026-01-03", "base_branch": "2.x",
                    "parser": {"maintained_branches_regex": r"^(2|1\.5)\.x$", "report_root": "^/r/"}}
            def again(**extra):
                jdump(p(ns, "scan.json"), {**scan, **extra})
                load_repo_config(ns)
                cmd_parse(ns)
                cmd_classify(ns)
                return {e["key"]: e for e in jload(outp(ns, "backlog.json")).values()}
            jdump(p(ns, "scan.json"), scan)
            load_repo_config(ns)
            client()
            cmd_collect(ns)
            cmd_collect(argparse.Namespace(**{**vars(ns), "all_runs": True}))
            c["calls start `delay` apart"] = now[0] >= 0.5 * (len(asked) - 1)
            bl, runs, listed = again(), load_ledger(ns), load_allruns(ns)
            fixed = {"fixed_by": {"pr": 5}}
            c["a fix links to the tracker's issue"] = [fixed_url(fixed, {"tracker": {"issue": "https://t.example.org/node/{number}"}}),
                                                       fixed_url(fixed, {}), fixed_url({}, {})] == [
                {"fixed_url": "https://t.example.org/node/5"}, {"fixed_url": ""}, {}]
            c["pull-requests.json takes a merge request address"] = [bool(PR_REF.match(x)) for x in (
                "o/r#1", "https://gl.example.org/g/p/-/merge_requests/9", "https://gl.example.org/g/p", "http://x.y/g/p/-/merge_requests/9")] == [
                True, True, False, False]
            c["every page is read, a running pipeline and another project's push are not runs"] = sorted(listed) == [1, 2, 3, 4, 5, 7]
            c["only pipelines with a failed test job are read: no lint, no job allowed to fail"] = sorted(runs) == [1, 2, 5, 7] and not {
                "/file/13", "/file/31", "/file/41"} & set(asked)
            c["a child takes its parent's source and its trigger job's name"] = [runs[5].get(k) for k in (
                "event", "workflow", "branch", "parent", "conclusion")] == ["schedule", "nightly", "1.5.x", 6, "failure"]
            c["a merge request's run: !number, target branch, fork"] = [runs[7].get(k) for k in ("branch", "base", "project")] == [
                "!9", "2.x", "fork/p"]
            c["a failed attempt whose last attempt passed is flaky, a job that failed twice is not"] = (
                bl["A\\WidgetTest::testF"]["classification"], runs[2]["passed_on_retry_job_ids"],
                bl["A\\WidgetTest::testK"]["classification"], "passed_on_retry_job_ids" in runs[1]) == ("flaky", [21], "unknown", False)
            c["jobs that name no test"] = sorted((r["job_id"], r["section"]) for r in load_failures(ns) if r["kind"] == "unattributed") == [
                (51, "no failed test in the JUnit report"), (52, "no JUnit report"), (71, "no JUnit report")]
            cmd_report(ns)
            cmd_candidates(ns)
            with open(outp(ns, "BACKLOG.md"), encoding="utf-8") as f:
                text = f.read()
            jobs = [j["url"] for n in ("candidates.json", "others.json") for r in jload(outp(ns, "candidates", n)) for j in r["jobs"]]
            c["links name the project the pipeline ran in"] = (
                "https://gl.example.org/fork/p/-/pipelines/7" in text and "https://gl.example.org/fork/p/-/jobs/71" in jobs
                and "https://gl.example.org/g/p/-/jobs/21" in jobs and "github.com" not in text + "".join(jobs))
            c["the brief names the report's file"] = "- Test: `a/tests/WidgetTest.php`" in "".join(
                open(f, encoding="utf-8").read() for f in glob.glob(outp(ns, "candidates", "*testF*.md")))
            rows = failed_runs_by_day(api_failed_runs(scan, "2026-01-01", "2026-01-03"), runs, listed, scan, "2026-01-01", "2026-01-03")
            c["scan-report explains a pipeline with no failed test job"] = "every difference is expected" in rows[0] and "no failed test job: 1 (4)" in rows[-1]
            c["the inputs alone rebuild the same files"] = rebuild_diff(ns.dir, from_cache=True) == [] == rebuild_diff(ns.dir)
            # ---- known breakages: applied by classify, never stored
            rule = {"job": "^Browser$", "branch": r"1\.5\.x", "label": "old engine"}
            c["a known breakage takes the jobs that name no test"] = again(known_breakages=[rule])["BREAKAGE old engine"]["classification"] == "real"
            c["on its branch only, and it leaves with its rule"] = not any(
                k.startswith("BREAKAGE") for x in ([dict(rule, branch="2.x")], []) for k in again(known_breakages=x))
            # ---- a second collect
            del asked[:]
            client()
            cmd_collect(ns)
            c["a second collect reads nothing again"] = not any(a.startswith("/file/") for a in asked)
            pipelines[0]["updatedAt"], pipelines[0]["status"] = "2026-01-03T09:00:00Z", "SUCCESS"
            pipelines[0]["jobs"] = page([fj(11, "Unit 1/2", True), fj(12, "Unit 1/2", True)])
            passed_jobs[1] = ["Unit 1/2"]
            client()
            cmd_collect(ns)
            bl = again()
            c["a job retried after the first scan: read again, no download"] = (
                bl["A\\WidgetTest::testK"]["classification"], load_ledger(ns)[1]["conclusion"]) == ("flaky", "success") and not any(
                a.startswith("/file/") for a in asked)
            # ---- errors
            pipelines[1]["updatedAt"] = "2026-01-03T09:30:00Z"
            for code, kind in ((403, gitlab_source.Refused), (503, gitlab_source.Retryable)):
                client()
                state["code"], n = code, len(asked)
                try:
                    cmd_collect(ns)
                    c[f"HTTP {code}"] = False
                except (SystemExit, RuntimeError) as e:
                    c[f"HTTP {code}"] = type(e) is kind and len(asked) - n == (1 if code == 403 else 5)
            state["code"] = None
            # ---- the same commit in several pipelines
            o = lambda job, run, **kw: dict({"run_id": run, "job_id": job, "job": "Unit 1/2", "branch": "2.x", "sha": "s", "excerpt": "boom",
                                             "_t": 0, "_series": 0, "_rerun": False, "_attempt": (run, "Unit 1/2")}, **kw)
            why = lambda *occ: classify("A::t", "test", list(occ), rules={"maintained_branches_regex": r"^2\.x$"})[1]
            c["two attempts of a job are one job of the commit"] = (
                "3 jobs of the same commit" in why(o(1, 1), o(2, 2), o(3, 3)), "single occurrence" in why(o(1, 1), o(2, 1), o(3, 2)),
                "single occurrence" in why(*(o(i, i, _passed_too=True) for i in (1, 2, 3)))) == (True, True, True)
            c["versions: 11.5.x before 11.x before main"] = [branch_version(b) for b in ("11.5.x", "12.0.x", "11.x", "main", "7.4")] == [
                (11, 5), (12, 0), (11, 98), (99, 99), (7, 4)]
            # ---- the tracker's list
            url, seen = "https://t.example.org/l?tag=1", []
            tracker = {"url": url, "items": "list", "number": "nid", "title": "t", "state": "s", "created": "c", "closed": ["2"]}
            def fetch(u):
                seen.append(u)
                if u.endswith("=2"):
                    raise RuntimeError(f"{u}: HTTP 404")
                return json.dumps({"list": [{"nid": str(5 + len(seen)), "t": f"[random] WidgetTest::testF {len(seen)}", "s": "2", "c": "0"}]})
            issues = tracker_issues(ns, tracker, fetch=fetch)
            c["the tracker's list ends at a missing page and is read once a day"] = (
                [i["number"] for i in issues], [i["state"] for i in issues], tracker_issues(ns, tracker, fetch=None) == issues, len(seen)) == (
                [6, 7], ["closed", "closed"], True, 3)
            t = [{"title": "WidgetTest fails"}, {"title": "MyWidgetTest fails"}]
            c["an issue matches by its test class, as a word"] = tracker_matches(t, search_terms({"key": "A\\WidgetTest::testF"})) == t[:1]
    finally:
        REPO = repo
        GITLAB.clear()
        _GITLAB.clear()
        _GITLAB.update(saved)
        apply_parser_config(cfg)
    c["sig_rules leave with their configuration"] = len(SIG_RULES) == len(DEFAULT_SIG_RULES)
    return c


def returned_pairs(fn):
    """Every [group, subgroup] literal `fn` returns, both sides of a conditional expression taken: {(g, s)}."""
    import ast
    import inspect
    import itertools
    import textwrap

    def alts(node):
        if isinstance(node, ast.IfExp):
            return alts(node.body) + alts(node.orelse)
        if isinstance(node, ast.List):
            return [tuple(p) for p in itertools.product(*(alts(x) for x in node.elts))]
        return [node.value] if isinstance(node, ast.Constant) else [None]
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    return {p for r in ast.walk(tree) if isinstance(r, ast.Return) and r.value is not None for p in alts(r.value)}


def method_path_covers(paths, f):
    """Whether METHOD-PATHS entries `paths` (a trailing / for a directory) cover the repository path `f`."""
    return any(f == p or (p.endswith("/") and f.startswith(p)) for p in paths)


def selftest_method_paths():
    """The method repository, a checkout that tracks no KNOWLEDGE.md at its root, tracks only METHOD-PATHS files;
    files listed from the repository root, with git. An analysis (KNOWLEDGE.md tracked) is not checked."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        top = subprocess.run(["git", "-C", here, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             check=True).stdout.strip()
        listed = subprocess.run(["git", "-C", top, "ls-files", "-z"], capture_output=True, text=True,
                                check=True).stdout.split("\0")
    except (OSError, subprocess.CalledProcessError):
        print("selftest method_paths: not a git work tree, tracked files not checked", file=sys.stderr)
        return {}
    c = {"method_path_covers: a directory entry covers its files, a file entry only itself": (
        method_path_covers(["a/", "b"], "a/x/y") and method_path_covers(["a/", "b"], "b")
        and not method_path_covers(["a/", "b"], "b/c") and not method_path_covers(["a/", "b"], "ab"))}
    if "KNOWLEDGE.md" in listed:
        return c
    with open(os.path.join(top, "METHOD-PATHS"), encoding="utf-8") as f:
        paths = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    outside = sorted(f for f in listed if f and not method_path_covers(paths, f))
    if outside:
        print(f"selftest method_paths: no tracked KNOWLEDGE.md, so this is the method repository, and "
              f"{len(outside)} tracked files are not in METHOD-PATHS: {outside[:10]}", file=sys.stderr)
    c["method repository: every tracked file is in METHOD-PATHS"] = not outside
    return c


def selftest_next():
    """`next`: who is eligible, the ranking, and the spread over the stacks: {check: passed}."""
    c = {}

    def names(cards):
        return [x["stack"] + str(x["n"]) for x in cards]

    def cards(spec):
        return [{"stack": x[0], "n": int(x[1])} for x in spec.split()]
    c["5 over 3 stacks: 2, 2, 1"] = names(spread(cards("a1 a2 a3 b1 b2 c1 c2"), 5)) == ["a1", "b1", "c1", "a2", "b2"]
    c["3 over 5 stacks: the three best"] = names(spread(cards("a1 a2 b1 c1 d1 e1"), 3)) == ["a1", "b1", "c1"]
    c["a stack that runs out leaves its place"] = names(spread(cards("a1 a2 a3 b1"), 4)) == ["a1", "b1", "a2", "a3"]
    c["fewer cards than asked"] = names(spread(cards("a1"), 3)) == ["a1"] and spread([], 3) == []

    def card(d, slug, failures, last, board="", prompt="x"):
        return {"dir": d, "id": f"{d}/{slug}", "board": board, "prompt": prompt, "failures": failures, "last_seen": last, "title": slug,
                "type": "flaky", "members": ["A::t#1"], "entries": 1, "ticket": ""}
    rows = {"groups.json": [card("one", "low", 2, "2026-12-01"), card("one", "late", 3, "2026-12-09"), card("one", "early", 3, "2026-12-02"),
                            card("one", "taken", 9, "2026-12-09", board="fix-1", prompt=""), card("one", "known", 1, "2026-12-01"),
                            card("one", "unknown", 1, "2026-12-01"), card("two", "bare", 5, "2026-12-01")],
            "candidates.json": [{"dir": "one", "cause": "known", "test": "A::t", "excerpt": "Idle timeout reached"},
                                {"dir": "one", "cause": "unknown", "test": "A::t", "excerpt": "boom"}], "others.json": []}
    scans = {"one": {"repo": "o/one", "stack": "s"}, "two": {"repo": "o/two"}}
    pats = [("/kb/PATTERNS.md", ("", "", "", ["Idle timeout"]))]
    el, one, setup, _ = next_cards("/kb/flaky-scan", scans, rows, pats)
    held = next_cards("/kb/flaky-scan", dict(scans, one=dict(scans["one"], parked="later")), rows, pats)
    c["a parked directory offers nothing, and says why"] = held[0] == held[1] == [] and {x["why"] for x in held[3]} == {"later"}
    hs = dict(scans, one=dict(scans["one"], on_hold="2026-12-26"))
    c["on hold: left out, and named; asked for by name: offered"] = split_held(hs, ()) == ({"o/one": "2026-12-26"}, {"one"}) and all(
        split_held(hs, (k,)) == ({"o/one": "2026-12-26"}, set()) for k in ("o/one", "one", "s")) and split_held(hs, ("o/two",)) == ({}, {"one"})
    c["ranked by failures, then the latest"] = [x["title"] for x in el] == ["late", "early", "low"]
    c["one failure: only with a known pattern"] = [(x["title"], x["pattern"]) for x in one] == [("known", "PATTERNS.md")]
    c["no stack: apart"] = [x["title"] for x in setup] == ["bare"]
    c["--repo by repository, name or stack"] = [len(next_cards("/kb/flaky-scan", scans, rows, pats, (k,))[0]) for k in (
        "o/one", "one", "s", "o/two")] == [3, 3, 3, 0]
    template, notes = fixer_template()
    g = dict(card("one", "low", 2, ""), id="low", mechanism="m {slug}", fix_idea="", evidence=[])
    free, held = (card_prompt(g, "o/one", "flaky-scan/one", template, notes, b) for b in ("", "fix-7"))
    c["prompt: the pick asked for once, or already made"] = ("claim low --board <id>" in free and "fix-7" not in free
                                                              and "fix-7" in held and "claim low --board" not in held)
    c["prompt: nothing left to fill, a brace of the text kept"] = all(
        not re.search(r"\{(?!slug\})\w+\}", x) and "m {slug}" in x for x in (free, held))
    return {f"next: {k}": v for k, v in c.items()}


def selftest_scan_all():
    """`scan-all` in a linked worktree of a throwaway repository, its scans faked: {check: passed}."""
    import contextlib
    import io
    c, old = {}, dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        os.environ.pop(k, None)
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        with tempfile.TemporaryDirectory() as fx:
            main, wt = os.path.join(fx, "kb"), os.path.join(fx, "kb", ".wt", "scan")

            def git(d, *g):
                return subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True).stdout.strip()

            def put(path, text, at=None):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
                if at:
                    os.utime(path, (at, at))

            def read(*path):
                with open(os.path.join(*path), encoding="utf-8") as fh:
                    return fh.read()
            for d in ("kb", "up", "two-fork"):
                subprocess.run(["git", "init", "-q", "-b", "main", os.path.join(fx, d)], check=True)
                for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "false")):
                    git(os.path.join(fx, d), "config", k, v)
            git(os.path.join(fx, "up"), "commit", "-q", "--allow-empty", "-m", "upstream")
            clone = os.path.join(fx, "two-fork")
            git(clone, "remote", "add", "origin", "https://example.org/me/two-fork")
            git(clone, "remote", "add", "upstream", "https://example.org/O/Two.git")
            git(clone, "config", f"url.{os.path.join(fx, 'up')}.insteadOf", "https://example.org/O/Two.git")
            for name, repo, size, extra in (
                    ("child", "o/one", 5, ', "until": "2026-12-01", "inherit_decisions_from": "one"'),
                    ("one", "o/one", 5, ', "until": "2026-12-01"'), ("two", "o/two", 900, ', "until": "2026-12-09", "nightly": false'),
                    ("held", "o/held", 1, ', "until": "2026-12-01", "on_hold": "2026-12-01"'), ("fresh", "o/fresh", 1, "")):
                put(os.path.join(main, "flaky-scan", name, "scan.json"), '{"repo": "%s"%s}\n' % (repo, extra))
                put(os.path.join(main, "flaky-scan", name, "failures.jsonl"), "x" * size)
            put(os.path.join(main, ".gitignore"), "cache/\n.cache/\n.wt/\n")
            git(main, "add", "-A")
            git(main, "commit", "-q", "-m", "start")
            git(main, "worktree", "add", "-q", "--detach", wt)
            put(os.path.join(main, "flaky-scan", "one", "cache", "parse", "1.json"), "old", 1000)
            put(os.path.join(main, "flaky-scan", "one", "cache", "logs", "2"), "newer", 4000)
            base = git(main, "rev-parse", "HEAD")
            here, out, calls, fail = os.path.join(wt, "flaky-scan"), os.path.join(fx, "out"), [], set()

            def run(d, name, *cmd):
                calls.append((name, *cmd))
                put(os.path.join(out, f"{name}.{cmd[0]}.log"), "first\nlast words\n")
                if cmd[0] == "scan":
                    put(os.path.join(d, "cache", "parse", "1.json"), "new", 2000)
                    put(os.path.join(d, "cache", "logs", "2"), "older", 3000)
                else:
                    put(os.path.join(out, f"{name}.scan-report.out"), "- `runs.jsonl`: 4 -> 7 rows, added 3, lost 0\n"
                        "- Failure records: 1 -> 3, added 2, lost 0.\n- Backlog: 9 -> 10, added 1 {'real': 1}\n"
                        "- a..b: 2 days differ (DISAGREE: 5 runs not explained)\n")
                return int((name, cmd[0]) in fail)

            def scan_all(**kw):
                del calls[:]
                ns = argparse.Namespace(**{"until": "2026-12-05", "parallel": 1, "dirs": None, "out": out, "quiet": True, **kw})
                with contextlib.redirect_stdout(io.StringIO()) as said:
                    try:
                        code = cmd_scan_all(ns, here, run)
                    except SystemExit as e:
                        code = str(e)
                return code, said.getvalue()
            fail.add(("one", "scan"))
            code, said = scan_all()
            c["largest repository first, a failed scan stops its lane: exit 1, named, with the log's last line"] = (
                code == 1 and [x[:2] for x in calls] == [("two", "scan"), ("two", "scan-report"), ("one", "scan")]
                and "FAILED one: scan: last words" in said and "not done: child, one" in said)
            c["on hold and never scanned: left out, and said"] = "On hold, not scanned: held" in said and "--since: fresh" in said
            c["the clone next to the main checkout is fetched, and is --repo"] = (
                calls[0][-2:] == ("--repo", clone) and git(clone, "log", "-1", "--format=%s", "upstream/main") == "upstream"
                and "--repo" not in calls[2])
            c["a directory scanned further by hand is not scanned back"] = calls[0][3] == "2026-12-09" and calls[2][3] == "2026-12-05"
            c["one line of figures"] = "done two: +3 runs, +2 failure records, +1 entries, 5 runs to explain, 0 s" in said
            fail.clear()
            git(wt, "commit", "-q", "--allow-empty", "-m", "a directory committed meanwhile")
            code, said = scan_all()
            c["the same command takes up what is left, the one others inherit from first"] = code == 0 and [x[0] for x in calls] == [
                "one", "one", "child", "child"] and "Done before: two" in said
            c["the reports compare with the commit of the first start"] = {x[3] for x in calls if x[1] == "scan-report"} == {base}
            c["newer cache files go to the main checkout, older ones do not"] = (
                read(main, "flaky-scan", "one", "cache", "parse", "1.json") == "new"
                and read(main, "flaky-scan", "one", "cache", "logs", "2") == "newer")
            c["nothing committed nor changed in git"] = git(wt, "status", "--porcelain") == ""
            c["another --until in the same --out is refused"] = "--out" in str(scan_all(until="2026-12-06")[0]) and not calls
            fresh = os.path.join(fx, "out2")
            code, said = scan_all(dirs=["held"], out=fresh) if not os.makedirs(fresh) else None
            c["on hold, but named: scanned"] = {x[0] for x in calls} == {"held"}
            c["an unknown name, or too many lanes: refused"] = "nope" in str(scan_all(dirs=["nope"], out=fresh)[0]) and (
                "--parallel" in str(scan_all(parallel=7)[0])) and not calls
    finally:
        os.environ.clear()
        os.environ.update(old)
    return {f"scan-all: {k}": v for k, v in c.items()}


def selftest_nightly():
    """`nightly` in a clone of a throwaway repository, its scans faked: {check: passed}."""
    import contextlib
    import io
    c, old = {}, dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")] + ["GITHUB_STEP_SUMMARY"]:
        os.environ.pop(k, None)
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        with tempfile.TemporaryDirectory() as fx:
            a, b = os.path.join(fx, "a"), os.path.join(fx, "b")

            def git(d, *g):
                return subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True).stdout.strip()

            def put(d, name, f, text):
                os.makedirs(os.path.join(d, "flaky-scan", name), exist_ok=True)
                with open(os.path.join(d, "flaky-scan", name, f), "w", encoding="utf-8") as fh:
                    fh.write(text)

            def push(d, message):
                git(d, "add", "-A")
                git(d, "commit", "-q", "-m", message)
                git(d, "push", "-q", "origin", "HEAD:main")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", os.path.join(fx, "o.git")], check=True)
            for d in (b, a):
                subprocess.run(["git", "clone", "-q", os.path.join(fx, "o.git"), d], capture_output=True, check=True)
                for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "false")):
                    git(d, "config", k, v)
                if d == b:
                    for name, at, extra in (("one", "2", ', "until": "2026-12-03"'), ("two", "1", ""), ("off", "0", ', "nightly": false'),
                                            ("held", "0", ', "on_hold": "2026-12-01"'), ("bad", "3", "")):
                        put(b, name, "scan.json", '{"repo": "o/%s", "until": "2026-12-01", "scanned_at": "%s"%s}\n' % (name, at, extra))
                        put(b, name, "failures.jsonl", "x\n")
                        put(b, name, "manual.json", '{\n "k": "old"\n}\n')
                    push(b, "start")
            calls, during, untils = [], [], {}

            def run(d, *cmd):
                name = os.path.basename(d)
                calls.append((name, cmd[0]))
                if cmd[0] == "scan":
                    untils[name] = cmd[2]
                    put(a, name, "failures.jsonl", "x\nnew\n")
                    put(a, name, "manual.json", '{\n "k": "nightly"\n}\n')
                    put(a, name, "resolve.json", "[]\n")
                    put(a, name, "notes.txt", "not a scan file\n")
                    while during:
                        during.pop()()
                return int(cmd[0] == "scan" and name == "bad")

            def nightly(**kw):
                del calls[:]
                ns = argparse.Namespace(**{"until": "2026-12-02", "overlap": 3, "minutes": 300, "dirs": None, "push": True, **kw})
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    code = cmd_nightly(ns, os.path.join(a, "flaky-scan"), run)
                return code, out.getvalue()

            def main_has(path):
                return git(os.path.join(fx, "o.git"), "show", f"main:flaky-scan/{path}")
            code, out = nightly()
            c["oldest scan first, \"nightly\": false left out"] = [n for n, k in calls] == ["two", "one", "bad"]
            c["on hold: not scanned, and said"] = "On hold, not scanned: held" in out
            c["a directory scanned further by hand is not scanned back"] = untils == {
                "one": "2026-12-03", "two": "2026-12-02", "bad": "2026-12-02"}
            c["a failed scan: exit 1, its files back, named"] = code == 1 and "bad" in out and main_has("bad/failures.jsonl") == "x" and (
                git(a, "status", "--porcelain", "--", "flaky-scan/bad") == "?? flaky-scan/bad/notes.txt")
            c["the others are in one commit, scan files only"] = main_has("one/failures.jsonl") == "x\nnew" and sorted(
                git(a, "show", "--name-only", "--format=", "HEAD").split("\n")) == sorted(
                f"flaky-scan/{n}/{f}" for n in ("one", "two") for f in ("failures.jsonl", "manual.json", "resolve.json"))

            def claim_():
                git(b, "pull", "-q", "--no-rebase", "origin", "main")
                put(b, "one", "manual.json", '{\n "k": "claimed"\n}\n')
                push(b, "claim")
            put(a, "one", "manual.json", '{\n "k": "x"\n}\n')
            during.append(claim_)
            real_put, put_ = put, lambda d, n, f, t: real_put(d, n, f, t.replace("nightly", "nightly 2"))
            put = put_
            code, out = nightly(dirs=["one"])
            c["conflict on manual.json: main's copy wins, classified again, pushed"] = code == 0 and "claimed" in main_has(
                "one/manual.json") and calls == [("one", "scan"), ("one", "all"), ("one", "link"), ("one", "all")]

            def other():
                git(b, "pull", "-q", "--no-rebase", "origin", "main")
                real_put(b, "two", "failures.jsonl", "x\nother\n")
                push(b, "another scan")
            put = lambda d, n, f, t: real_put(d, n, f, t.replace("new", "newer").replace("nightly", "nightly 3"))
            during.append(other)
            code, out = nightly(dirs=["two"])
            c["any other conflict: exit 2, nothing pushed"] = code == 2 and "Not pushed" in out and main_has("two/failures.jsonl") == "x\nother"
            c["on hold, but named: scanned"] = nightly(dirs=["held"], push=False) and [n for n, k in calls] == ["held"]
            put = real_put
            c["several at a time: each scanned once, the failed one named"] = nightly(parallel=3, push=False)[0] == 1 and sorted(calls) == [
                ("bad", "scan"), ("one", "scan"), ("two", "scan")]
            c["no time left: the rest is named, not scanned"] = "No time left for" in nightly(minutes=-1, push=False)[1] and not calls
    finally:
        os.environ.clear()
        os.environ.update(old)
    return {f"nightly: {k}": v for k, v in c.items()}


def selftest_rules():
    """The rules kept as code outside this file, and the documents' references, keys and size (test_rules.py): {test: passed}."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import test_rules
    return test_rules.results()


def selftest_worktrees():
    """board/worktrees.py keeps every worktree that something would be lost with: {check: passed}."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "board", "worktrees.py")
    spec = importlib.util.spec_from_file_location("worktrees", path)
    wt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wt)
    c, old = {}, dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[k]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        with tempfile.TemporaryDirectory() as fx:
            def git(d, *g):
                subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True)

            def write(*parts):
                os.makedirs(os.path.dirname(os.path.join(fx, *parts)), exist_ok=True)
                with open(os.path.join(fx, *parts), "w", encoding="utf-8") as f:
                    f.write("x")
            for name in ("kb", "r-fork"):
                subprocess.run(["git", "init", "-q", "--bare", "-b", "main", os.path.join(fx, name + ".git")], check=True)
                subprocess.run(["git", "clone", "-q", os.path.join(fx, name + ".git"), os.path.join(fx, name)], capture_output=True, check=True)
                for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "false")):
                    git(os.path.join(fx, name), "config", k, v)
                with open(os.path.join(fx, name, ".gitignore"), "w", encoding="utf-8") as f:
                    f.write("cache/\nvendor/\n.env.local\n")
                git(os.path.join(fx, name), "add", "-A")
                git(os.path.join(fx, name), "commit", "-q", "-m", "x")
                git(os.path.join(fx, name), "push", "-q", "origin", "HEAD:main")
            kb, fork = os.path.join(fx, "kb"), os.path.join(fx, "r-fork")
            for n in ("clean", "logs"):
                git(kb, "worktree", "add", "-q", "-b", n, os.path.join(fx, "kb-" + n))
            write("kb-logs", "flaky-scan", "one", "cache", "log")
            names = ("done", "open", "dirty", "ahead", "locked", "env")
            for n in names:
                git(fork, "worktree", "add", "-q", "-b", n, os.path.join(fx, "f-" + n))
                git(fork, "push", "-q", "origin", n)
                write("f-" + n, "vendor", "a")
            write("f-dirty", "new")
            write("f-env", ".env.local")
            git(os.path.join(fx, "f-ahead"), "commit", "-q", "--allow-empty", "-m", "y")
            git(fork, "worktree", "lock", os.path.join(fx, "f-locked"))
            recs = [{"id": n, "stage": "created" if n == "open" else "merged", "fork_repo": "o/r-fork", "fix_branch": n} for n in names]

            def run(**kw):
                got = wt.main(recs, kb, None, kw.get("apply", False), kw.get("remove", []))
                return {os.path.basename(r["path"]): r for r in got}
            rows = run()
            c["why each is kept"] = {n: [k.split(":")[0] for k in r["keep"]] for n, r in rows.items()} == {
                "kb-clean": [], "kb-logs": ["scan logs in flaky-scan/*/cache/"], "f-done": [], "f-open": [],
                "f-dirty": ["modified or untracked"], "f-ahead": ["a commit that is not on origin"], "f-locked": ["locked"],
                "f-env": ["ignored files"]}
            c["listing removes nothing"] = not any("removed" in r for r in rows.values())
            rows = run(apply=True)
            c["--apply removes the final, clean fix only"] = [n for n, r in rows.items() if r.get("removed")] == ["f-done"]
            c["the others are still there"] = all(os.path.isdir(os.path.join(fx, n)) for n in rows if n != "f-done")
            rows = run(remove=[os.path.join(fx, "kb-clean"), os.path.join(fx, "kb-logs")])
            c["--remove obeys the same reasons"] = [n for n, r in rows.items() if r.get("removed")] == ["kb-clean"]
    finally:
        os.environ.clear()
        os.environ.update(old)
    return {f"worktrees: {k}": v for k, v in c.items()}


def selftest_trials():
    """`trials` in an analysis that tries two pieces in one file and ports one: {check: passed}."""
    c, old = {}, dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[k]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        with tempfile.TemporaryDirectory() as fx:
            m, a = os.path.join(fx, "m"), os.path.join(fx, "a")

            def git(d, *g):
                return subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True).stdout.strip()

            def commit(d, message, **files):
                for name, text in files.items():
                    with open(os.path.join(d, name.replace("_", "-")), "w", encoding="utf-8") as f:
                        f.write(text)
                git(d, "add", "-A")
                git(d, "commit", "-q", "-m", message)
                return git(d, "rev-parse", "HEAD")

            def lines(*tops):  # one file, a hunk per piece, far enough apart to merge apart
                return "\n".join([tops[0], *"abcdefgh", tops[1], ""])

            def ident(d):
                for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "false")):
                    git(d, "config", k, v)
            subprocess.run(["git", "init", "-q", "-b", "main", m], check=True)
            ident(m)
            commit(m, "[M] start", METHOD_PATHS="METHOD-PATHS\nrules\n", rules=lines("one", "two"))
            subprocess.run(["git", "clone", "-q", "-o", "method", m, a], capture_output=True, check=True)
            ident(a)

            def run():
                return "\n".join(trials(a, "method/main"))
            c["nothing tried"] = "not ported" not in run() and "differ" in run() and run().endswith("none")
            commit(a, "[A] own", KNOWLEDGE="x")
            commit(a, "[T] first: a", rules=lines("ONE", "two"))
            upto = commit(a, "[T] second: b", rules=lines("ONE", "TWO"))
            got = run()
            c["both pieces listed, own commits not"] = ("first: 1 trial commit not ported" in got and "own" not in got
                                                        and "second: 1 trial commit not ported" in got and "rules" in got)
            commit(m, f"[M] a, general\n\nPorts: first {upto}", rules=lines("ONE", "two"))
            git(a, "fetch", "-q", "method")
            c["a port not merged here changes nothing"] = "first: 1" in run() and "1 commit not merged here" in run()
            git(a, "merge", "-q", "--no-edit", "method/main")
            got = run()
            c["ported piece gone, the other one intact"] = "first:" not in got and "second: 1" in got and "warning" not in got
            with open(os.path.join(a, "rules"), encoding="utf-8") as f:
                c["the other piece's hunk survives the port"] = f.read() == lines("ONE", "TWO")
            commit(a, "[T] first: again", rules=lines("ONE!", "TWO"))
            c["a trial made after the port is listed"] = "first: 1" in run()
            commit(m, f"[M] both\n\nPorts: first {git(a, 'rev-parse', 'HEAD')}\nPorts: second {git(a, 'rev-parse', 'HEAD')}",
                   other="y")
            git(a, "fetch", "-q", "method")
            git(a, "merge", "-q", "--no-edit", "method/main")
            c["a hunk the port left out is named"] = "warning: no unported trial touches rules" in run()
            commit(a, "[T] third: mixed", rules=lines("1", "2"), KNOWLEDGE="z")
            c["a trial that touches an own file is named"] = "does not own: KNOWLEDGE" in run()
    finally:
        os.environ.clear()
        os.environ.update(old)
    return {f"trials: {k}": v for k, v in c.items()}


def selftest_progress():
    """Progress lines: threshold, counts, nesting, and what --quiet and stdout hold: {check: passed}."""
    global PROGRESS_EVERY, _ACTIVE_STEPS
    c, every, active = {}, PROGRESS_EVERY, _ACTIVE_STEPS
    try:
        _ACTIVE_STEPS = []
        c["nothing runs: no line"] = progress_line(1e9) is None
        with RunStep("scan: x") as top:
            top.start = 100.0
            items = with_progress("jobs", "abc")
            next(items), next(items)
            _ACTIVE_STEPS[1].start, _ACTIVE_STEPS[1].note = 105.0, "2 errors"
            c["under the threshold: no line"] = progress_line(100 + every / 2) is None
            c["steps nested, counted, timed"] = progress_line(120.0) == "... scan: x, 20 s > jobs 1/3 (2 errors), 15 s"
            c["the items are unchanged"] = list(items) == ["c"] and list(with_progress_of("r", 2, iter([1, 2]))) == [1, 2]
            c["a finished step leaves"] = [x.label for x in _ACTIVE_STEPS] == ["scan: x"]
        try:
            with RunStep("fails"):
                raise ValueError
        except ValueError:
            c["a failed step leaves"] = _ACTIVE_STEPS == []
    finally:
        PROGRESS_EVERY, _ACTIVE_STEPS = every, active
    # the real command line: a slow command, with and without --quiet, before or after the command name
    code = ("import sys, time; sys.path.insert(0, sys.argv.pop(1)); import flaky_scan as f; f.PROGRESS_EVERY = 0.05\n"
            "def slow(args):\n    with f.RunStep('slow', 2):\n        time.sleep(0.6)\n    print('{}')\n"
            "f.cmd_pages = slow; f.main()")
    def run(*argv):
        return subprocess.Popen([sys.executable, "-B", "-c", code, os.path.dirname(os.path.abspath(__file__)), *argv],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    loud, before, after = [x.communicate() for x in (run("pages", "--out", "x"), run("--quiet", "pages", "--out", "x"),
                                                     run("pages", "--out", "x", "--quiet"))]
    c["progress on stderr by default"] = "... slow 0/2" in loud[1]
    c["stdout holds the result only"] = loud[0] == before[0] == after[0] == "{}\n"
    c["--quiet, before or after the command: no line"] = before[1] == after[1] == ""
    return c


def selftest_board_groups():
    """BOARD_GROUPS against what board_group returns and what the site's page lists: {check: passed}."""
    c = {}
    returned = returned_pairs(board_group)
    c["board_group returns only BOARD_GROUPS pairs, each of them"] = returned == set(BOARD_GROUPS)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "pages", "index.html"), encoding="utf-8") as f:
        html = f.read()
    subs = set(re.findall(r'<details class="cd-sub" data-g="([^"]+)" data-s="([^"]+)"', html))
    tallies = re.findall(r'<div class="cd-tally" data-g="([^"]+)" data-s="([^"]+)"', html)
    c["the sections it counts and does not list: COUNTED"] = sorted(tallies) == sorted(("others", s) for s in COUNTED) and not subs & set(tallies)
    subs |= set(tallies)
    cards = {(g, "") for g in re.findall(r'<details class="cd-g" data-g="([^"]+)" data-cards', html)}
    shown = {(g, x) for g, s in BOARD_GROUPS for x in SITE_SPLITS.get((g, s), (s,))} | SITE_ONLY
    c["board/pages/index.html lists every BOARD_GROUPS pair, SITE_SPLITS applied, SITE_ONLY, and no other"] = (
        shown <= subs | cards and subs <= shown and {g for g, s in SITE_SPLITS if not s} <= {g for g, _ in cards})
    prs = {"fix-1": "o/r#7", "fix-2": "https://gitlab.example.org/o/r/-/merge_requests/9"}
    def place(state, pr, **kw):
        """Where an open entry goes: its fold when it is on its record's card, else its group's second name, or its first alone."""
        b = "fix-1" if pr else "fix-3"
        states = {b: state} if state else {}
        group, _, more = site_place(dict({"group": ["board", ""], "board": b, "repo": "o/r", "status": "triaged"}, **kw), prs, states)
        return fix_fold(b, [more], prs, states) if group == ["board", ""] else group[1] or group[0]
    before = ("investigating", "fix-proposed", "in-review", "rework", "green")
    opened = ("created", "ci-failed", "waiting-for-review", "commented", "commented-action", "requested-change")
    c["an open entry, by the stage of its record: with a pull request of ours, without"] = {
        stage: (place(st, True), place(st, False)) for stage, st in STAGE_STATES.items()} == {
        **{x: ("open", "wip") for x in before}, **{x: ("open", "open") for x in opened}, "maintainer-hold": ("draft", "draft"),
        "on-hold": ("open", "inconclusive"), "already-open": ("open-elsewhere", "open-elsewhere"), "merged": ("merged", "merged"),
        **{x: ("closed", "analyzed") for x in ("rejected", "dropped", "already-fixed")}}
    c["every fold is reachable"] = {place(st, pr) for st in ("", *STAGE_STATES.values()) for pr in (True, False)} & set(FIX_FOLDS) == set(FIX_FOLDS)
    c["a record that ended with no pull request: what to do with it"] = [
        site_place({"group": ["board", ""], "board": "fix-3"}, prs, {"fix-3": st})[2] for st in ("closed", "dropped", "already-fixed")] == [
        {"ended": "release"}, {"ended": "release"}, {"ended": "close"}]
    c["the snapshot lags: an entry its pull request fixed makes it merged"] = [
        fix_fold("fix-1", rows, prs, {"fix-1": "open"}) for rows in ([{"done": True}, {}], [{}])] == ["merged", "open"]
    c["a draft: a maintainer's by its stage, ours by its field, only while open"] = [
        fix_state({"stage": x, "draft": d}) for x, d in (("maintainer-hold", ""), ("created", True), ("created", False), ("created", "true"),
                                                        ("green", True), ("merged", True))] == ["draft", "draft", "open", "open", "wip", "merged"]
    c["someone else's pull request: a public address only"] = [pr_ref(x) for x in (
        "https://github.com/o/r/pull/7", "https://github.com/o/r/pull/7/", "https://gitlab.example.org/o/r/-/merge_requests/9",
        "https://claude" + ".ai/x", "see o/r", None)] == ["o/r#7", "o/r#7", "https://gitlab.example.org/o/r/-/merge_requests/9", "", "", ""]
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "index.html"), encoding="utf-8") as f:
        stages = re.search(r"const STAGES = \[([^\]]*)\]", f.read())
    c["STAGE_STATES holds the board page's stages"] = set(re.findall(r"'([^']+)'", stages.group(1))) == set(STAGE_STATES)
    c["no state read: the pull request decides"] = [place("", pr) for pr in (True, False)] == ["open", "wip"]

    def fixed(states=None, status="fixed", **kw):
        group, board, more = site_place({"group": ["others", "fixed" if status == "fixed" else "ruled"], "status": status, "repo": "o/r", **kw},
                                        prs, states or {})
        return board if group == ["board", ""] and more == {"done": True} else group[1]
    done, commit = {"fix-1": "merged", "fix-2": "merged"}, "https://github.com/o/r/commit/abc"
    c["fixed by one of ours: on the card of that pull request, whatever its own record"] = [
        fixed(fixed_pr=7), fixed(fixed_pr=7, repo="O/R"), fixed({"fix-3": "closed"}, fixed_pr=7, board="fix-3"),
        site_place({"group": ["others", "fixed"], "repo": "o/r", "fixed_pr": 7, "board": "fix-1-82"}, {**prs, "fix-1-82": "o/r#7"}, {})[1]] == [
        "fix-1", "fix-1", "fix-1", "fix-1-82"]
    c["fixed by someone else, whatever its record: a number, another repository's, a commit alone"] = [
        fixed(done, fixed_pr=8, board="fix-1"), fixed(fixed_pr=7, repo="x/y"), fixed(done, fixed_commit=commit, board="fix-1")] == ["fixed-elsewhere"] * 3
    c["what fixed it is not known, or is a GitLab issue: a merged record is taken for it"] = [
        fixed(states, board=b, **kw) for states, b, kw in (
            (done, "fix-1", {"fixed_pr": 0}), ({}, "fix-1", {}), (done, "fix-2", {"fixed_pr": 7, "fixed_url": ""}), (done, "", {"fixed_pr": 7, "fixed_url": ""}),
            ({"fix-2": "open"}, "fix-2", {"fixed_pr": 7, "fixed_url": "https://x"}),
            (done, "fix-2", {"fixed_commit": "https://gitlab.example.org/o/r/-/commit/abc"}))] == [
        "fix-1", "fixed-elsewhere", "fix-2", "fixed-elsewhere", "fixed-elsewhere", "fix-2"]
    c["ruled out: wontfix follows a recorded fix, not-flaky never"] = [fixed(done, st, board="fix-1", **kw) for st, kw in (
        ("wontfix", {"fixed_pr": 8}), ("wontfix", {"fixed_pr": 7}), ("wontfix", {"fixed_commit": commit}), ("wontfix", {}),
        ("not-flaky", {"fixed_pr": 8}), ("not-flaky", {}))] == ["fixed-elsewhere", "fix-1", "fixed-elsewhere", "ruled", "ruled", "ruled"]
    c["other groups stay"] = [site_place({"group": list(g), "board": "fix-1", "status": "x"}, prs, done) for g in (
        ("ci", "fix"), ("regressed", "again"), ("analyzed", ""))] == [(["ci", "fix"], "fix-1", {}), (["regressed", "again"], "fix-1", {}),
                                                                       (["analyzed", ""], "fix-1", {})]
    return c


def selftest_site_fix_cards():
    """site_fix_cards on merged rows of two directories of one repository and one of another: {check: passed}."""
    def row(test, group, board="", dir="a", repo="o/r", **kw):
        return dict({"test": test, "sig": "s", "group": group, "board": board, "dir": dir, "repo": repo, "occurrences": 2, "status": "fixed",
                     "last_seen": "2026-11-0" + str(len(test)), "branches": ["main"], "class": "flaky", "cause": ""}, **kw)

    def card(cid, board, group, *tests, **kw):
        return {"id": cid, "dir": "a", "board": board, "group": group, "members": [f"{t}#s" for t in tests], "title": cid, "failures": 2,
                "last_seen": "x", "prompt": "", **kw}
    fixed, ruled, held = ["others", "fixed"], ["others", "ruled"], ["board", ""]
    merged = {"candidates.json": [
        row("T1", held, "fix-1"), row("T2", held, "fix-9", cause="ci"), row("T3", ["regressed", "open"], "fix-2"), row("T4", ["analyzed", ""], cause="z"),
        row("T5", held, "fix-5"), row("T6", held, "fix-6"), row("T7", held, "fix-7"), row("T8", held, "fix-8")],
        "others.json": [
        row("F1", fixed, "fix-1", occurrences=5, branches=["main", "x"], fixed_pr=1), row("F2", fixed, "fix-3", "b", cause="c2", dirs=["b", "a"], fixed_pr=2),
        row("F3", ruled, "fix-2", status="not-flaky"), row("F4", fixed), row("F5", fixed, "ci-1", fixed_pr=5), row("F6", fixed, "fix-2", "c", "x/y"),
        row("F7", fixed, "fix-2", fixed_pr=9), row("F8", fixed, "fix-4", cause="c4")],
        "groups.json": [
        card("a/c1", "fix-1", held, "T1"), card("a/fix-9", "fix-9", held, "T2"), card("a/fix-5", "fix-5", held, "T5"), card("a/fix-6", "fix-6", held, "T6"),
        card("a/fix-7", "fix-7", held, "T7"), card("a/fix-8", "fix-8", held, "T8"),
        card("a/z", "", ["analyzed", ""], "T4", prompt="p"), card("a/e", "ci-1", ["ci", "fix"])]}
    before = json.dumps(merged, sort_keys=True)
    causes = {"a": {"c2": {"board": "fix-2", "title": "two", "mechanism": "m", "evidence": ["e"]}, "c4": {"title": "four"}}, "b": {}, "c": {}}
    got = site_fix_cards(merged, causes, {"fix-1": "o/r#1", "fix-2": "o/r#2", "ci-1": "o/r#5", "fix-8": "o/r#8"}, {
        "fix-1": "merged", "fix-2": "merged", "fix-4": "merged", "fix-5": "hold", "fix-6": "already-open", "fix-7": "dropped", "fix-8": "closed"})
    rows = {r["test"]: r for n in ("candidates.json", "others.json") for r in got[n]}
    cards = {g["id"]: g for g in got["groups.json"]}
    one, two = cards.get("a/c1", {}), cards.get("a/c2", {})
    where = [(g.get("dirs") or [g["dir"]], m, g["group"]) for g in got["groups.json"] for m in g["members"]]
    c = {
        "the merged rows are not changed": json.dumps(merged, sort_keys=True) == before,
        "no row lost": sorted(rows) == sorted(r["test"] for n in ("candidates.json", "others.json") for r in merged[n]),
        "every row of a card group is in one card of its group, found by its directory": all(
            sum(f"{t}#s" == m and r["dir"] in ds and g == r["group"] for ds, m, g in where) == (r["group"][0] in ("board", "analyzed"))
            for t, r in rows.items()),
        "a card takes the entries its pull request fixed, their failures and branches": (
            one.get("members"), one.get("entries"), one.get("open_tests"), one.get("failures"), one.get("branches"), one.get("group"), one.get("title")) == (
            ["F1#s", "T1#s"], 2, 1, 7, ["main", "x"], ["board", "merged"], "a/c1"),
        "another record's entry, a card of its own, texts from the cause in another directory": (
            two.get("members"), two.get("board"), two.get("dir"), two.get("dirs"), two.get("title"), two.get("mechanism"), two.get("evidence")) == (
            ["F2#s"], "fix-2", "a", ["a", "b"], "two", "m", ["e"]) and rows["F2"]["board"] == "fix-2",
        "one record, two repositories: two cards": cards.get("c/fix-2", {}).get("members") == ["F6#s"],
        "no cause: no title": cards.get("c/fix-2", {}).get("title") == "",
        "the one cause its entries name": cards.get("a/c4", {}).get("title") == "four",
        "each row's place": {t: "/".join(r["group"]) for t, r in rows.items()} == {
            "T1": "board/merged", "T2": "board/wip", "T3": "regressed/open", "T4": "analyzed/", "T5": "triaged/inconclusive",
            "T6": "others/open-elsewhere", "T7": "analyzed/", "T8": "board/closed", "F1": "board/merged", "F2": "board/merged",
            "F3": "others/ruled", "F4": "others/fixed-elsewhere", "F5": "others/fixed-here", "F6": "board/merged", "F7": "others/fixed-elsewhere",
            "F8": "board/merged"},
        "marks": [t for t in sorted(rows) if rows[t].get("done")] == ["F1", "F2", "F6", "F8"] and [t for t in rows if rows[t].get("hold")] == ["T5"],
        "ended with no pull request: its card in To fix, no prompt, what to do": (
            cards["a/fix-7"]["group"], cards["a/fix-7"]["ended"], cards["a/fix-7"]["prompt"]) == (["analyzed", ""], "release", ""),
        "no card left for an entry shown as a row": not {"a/fix-5", "a/fix-6"} & set(cards),
        "the other cards stay": [cards[i] for i in ("a/z", "a/e")] == merged["groups.json"][-2:]}
    return c


def selftest_pages():
    """`pages` in a throwaway analysis: {check: passed}. Directory `one` holds a flaky entry on board record fix-1, a real
    one and one ruled not flaky; `x`, under selftest/configs/, and `two`, not tracked, are not scan directories of the site."""
    global REPO
    import contextlib
    import io
    from xml.etree import ElementTree
    def found(x):
        return [t for _, t in private_texts(x)]
    c = {"private text: an id after a line break": found({"a": ["note\ntrig_abcdefghijkl"]}) == ["trig_abcdefghijkl"],
         "private text: an address, session and task ids, tokens": len(found([
             "https://claude" + ".ai/x", "session_01" + "a" * 22, "local_0a1b2c3d-", "cse_" + "a" * 12, "ghp_" + "a" * 36,
             "github_pat_" + "a" * 22, "sk-ant-" + "a" * 12])) == 7,
         "private text: PHP's session functions pass": found(["T::t@session_regenerate_id: {", "session_start()", "local_x"]) == []}
    real = {}
    for n in ("index.html", "icon.svg"):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "pages", n), encoding="utf-8") as f:
            real[n] = f.read()
    try:
        ElementTree.fromstring(real["icon.svg"])
        c["icon.svg is well formed, each colour mark once"] = all(real["icon.svg"].count(m) == 1 for m in ICON_MARKS.values())
    except ElementTree.ParseError:
        c["icon.svg is well formed, each colour mark once"] = False
    c["the page links icon.svg and its policy lets it load"] = (
        f'<link rel="icon" type="image/svg+xml" href="icon.svg?v={BUILD_MARK}">' in real["index.html"]
        and "img-src 'self'" in real["index.html"])
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "index.html"), encoding="utf-8") as f:
        c["the board page draws icon.svg"] = real["icon.svg"][real["icon.svg"].find("<g "):real["icon.svg"].find("</svg>")].strip() in f.read()
    repo, cfg, env = REPO, dict(CFG), os.environ.pop("GITHUB_REPOSITORY", None)
    try:
        with tempfile.TemporaryDirectory() as fx:
            here, out = os.path.join(fx, "flaky-scan"), os.path.join(fx, "site")
            os.makedirs(os.path.join(fx, "board", "pages"))
            for n in PAGE_FILES:
                with open(os.path.join(fx, "board", "pages", n), "w", encoding="utf-8") as f:
                    f.write(f"{n} v={BUILD_MARK}\n" + (" ".join(ICON_MARKS.values()) if n == "icon.svg" else ""))

            def git(*a):
                return subprocess.run(["git", "-C", fx, "-c", "user.name=t", "-c", "user.email=t@example.org", "-c",
                                       "commit.gpgsign=false", *a], capture_output=True, text=True, check=True).stdout.strip()

            def build(name="site"):
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        cmd_pages(argparse.Namespace(out=os.path.join(fx, name)), here)
                        return ""
                    except SystemExit as ex:
                        return str(ex)

            def state(name):
                d = os.path.join(here, name)
                jdump(os.path.join(d, "scan.json"), {"repo": "o/r", "until": "2026-11-20"})
                return d

            def hold(d, day):
                path = os.path.join(d, "scan.json")
                with open(path, encoding="utf-8") as f:
                    text = with_hold(f.read(), day)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            one = state("one")
            state("selftest/configs/x")
            with open(os.path.join(one, "runs.jsonl"), "w", encoding="utf-8") as f, \
                    open(os.path.join(one, "failures.jsonl"), "w", encoding="utf-8") as ff:
                for rid, key, excerpt in ((1, "A::t", "Idle timeout reached"), (2, "A::t", "Idle timeout reached"),
                                          (3, "R::t", 'Class "Foo" not found'), (4, "N::t", "no route")):
                    row = {"run_id": rid, "branch": f"x:b{rid}", "workflow": "u.yml", "sha": f"s{rid}", "date": f"2026-11-1{rid}",
                           "conclusion": "failure", "event": "pull_request"}
                    f.write(json.dumps(dict(row, failed_job_ids=[rid], parsed_job_ids=[rid])) + "\n")
                    ff.write(json.dumps(dict(row, job_id=rid, job="Unit", key=key, kind="test", sig=sig_of("test", excerpt),
                                             section="failure", excerpt=excerpt, component=None)) + "\n")
            manual = os.path.join(one, "manual.json")
            jdump(manual, {f"A::t#{sig_of('test', 'Idle timeout reached')}": {"status": "fix-proposed", "board": "fix-1",
                                                                              "classification_override": "flaky", "stray": 1},
                           f"N::t#{sig_of('test', 'no route')}": {"status": "not-flaky"}})
            with open(manual, encoding="utf-8") as f:
                before = f.read()
            with open(os.path.join(fx, ".gitignore"), "w", encoding="utf-8") as f:
                f.write("out/\nsite*/\n")
            prs = os.path.join(here, "pull-requests.json")
            jdump(prs, {"fix-1": "o/r#7"})
            git("init", "-q")
            git("add", "-A")
            git("commit", "-q", "-m", "x")
            state("two")
            c["builds"] = build() == ""
            got = {n: jload(os.path.join(out, "data", n + ".json")) or {"meta": {}, "rows": []}
                   for n in ("candidates", "others", "groups", "pipe")}
            commit = git("rev-parse", "HEAD")
            c["tracked directories only"] = [r["dir"] for r in got["pipe"]["rows"]] == ["one"]
            with contextlib.redirect_stderr(io.StringIO()):
                pipes = repo_pipes(tracked_state_dirs(here))
            c["pipe --all: one row per repository, its oldest day"] = [
                (k, v["at"], v["dirs"]) for k, v in pipes.items()] == [("o/r", "2026-11-20", ["one"])]
            with contextlib.redirect_stderr(io.StringIO()):
                hold(one, "2026-12-26")
                c["pipe --all: on hold, no count unless asked"] = all_pipes([one]) == [
                    {"repo": "o/r", "on_hold": "2026-12-26", "dirs": ["one"]}] and [
                    (r["on_hold"], r["at"]) for r in all_pipes([one], True)] == [("2026-12-26", "2026-11-20")]
                git("commit", "-qam", "held")
                c["on hold: nothing of it on the site"] = build("site3") == "" and all(
                    jload(os.path.join(fx, "site3", "data", n + ".json"))["rows"] == [] for n in got) and "o/r" not in "".join(
                    open(os.path.join(fx, "site3", "data", n + ".json"), encoding="utf-8").read() for n in got)
                hold(one, "")
                git("commit", "-qam", "resumed")
            c["manual.json is not rewritten"] = open(manual, encoding="utf-8").read() == before
            c["meta: plain values, no repository outside Actions"] = (
                got["others"]["meta"].get("commit"), got["others"]["meta"].get("repository")) == (commit, "")
            c["real bugs and the ruled ones: counted"] = got["others"]["meta"].get("counted") == dict.fromkeys(
                COUNTED, {"entries": 1, "messages": 1, "by_repo": [{"repo": "o/r", "dirs": ["one"], "messages": 1, "entries": 1}]})
            c["the pull request on the row and on the card"] = [
                x.get("pr") for n in ("candidates", "groups") for x in got[n]["rows"]] == ["o/r#7", "o/r#7"]
            published = "".join(open(os.path.join(out, "data", n), encoding="utf-8").read() for n in os.listdir(os.path.join(out, "data")))
            c["... and not published"] = got["others"]["rows"] == [] and "A::t" in published and not (
                "R::t" in published or "N::t" in published)
            def text(n):
                with open(os.path.join(out, n), encoding="utf-8") as f:
                    return f.read()
            c["the page carries the commit"] = all(text(n).startswith(f"{n} v={commit}\n") for n in PAGE_FILES)
            c["no site.json: a grey icon"] = text("icon.svg").endswith("\n#4a4f5a #d5d8de")
            site = os.path.join(here, "site.json")
            jdump(site, {"icon": {"light": "#009cde", "dark": "#009cdf"}})
            build()
            c["the icon takes the colours of site.json"] = text("icon.svg").endswith("\n#009cde #009cdf")
            stopped = []
            for bad in ({"icon": {"light": "blue", "dark": "#009cde"}}, {"icno": ICON_DEFAULT}, {}, []):
                jdump(site, bad)
                stopped.append("site.json" in build("site2"))
            c["a malformed site.json stops it"] = all(stopped)
            os.remove(site)
            c["no fix-states.json: no date, the pull request decides"] = (
                got["groups"]["meta"].get("states_read_on"), [r["group"] for r in got["groups"]["rows"]]) == ("", [["board", "open"]])
            states = os.path.join(here, "fix-states.json")
            jdump(states, {"read_on": "2026-12-24", "states": {"fix-1": "draft"}})
            build()
            g = jload(os.path.join(out, "data", "groups.json"))
            c["the state read from the board, and its day"] = (g["meta"]["states_read_on"], [r["group"] for r in g["rows"]]) == (
                "2026-12-24", [["board", "draft"]])
            jdump(states, {"read_on": "2026-12-24", "states": {"fix-1": "on-hold"}})
            c["a board stage, not a state, stops it"] = "fix-1" in build("site2")
            os.remove(states)
            os.environ["GITHUB_REPOSITORY"] = "o/kb"
            build()
            c["repository from Actions"] = jload(os.path.join(out, "data", "pipe.json"))["meta"]["repository"] == "https://github.com/o/kb"
            jdump(prs, {"fix-1": "https://github.com/o/r/pull/7"})
            c["a malformed pull request stops it"] = "fix-1" in build("site2")
            jdump(prs, {})
            jdump(manual, {"A::t#" + sig_of("test", "Idle timeout reached"): {"status": "fixed", "fixed_by": {"pr": 1}, "notes": "see\ntrig_abcdefghijkl"}})
            c["an uncommitted change stops it"] = "one/manual.json" in build("site2")
            git("commit", "-q", "-am", "y")
            c["private text stops it, nothing written"] = "private text" in build("site2") and not os.path.exists(os.path.join(fx, "site2"))
    finally:
        REPO = repo
        apply_parser_config(cfg)
        os.environ.pop("GITHUB_REPOSITORY", None)
        if env is not None:
            os.environ["GITHUB_REPOSITORY"] = env
    return c


def selftest_claim():
    """`claim` in two clones of a throwaway bare repository: {check: passed}. Competing pushes come from a pre-push
    hook, which runs after git has read the remote's main, so the remote itself rejects the claim."""
    global REPO
    c = {}
    repo, cfg, old = REPO, dict(CFG), dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[k]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        with tempfile.TemporaryDirectory() as fx:
            a, b = os.path.join(fx, "a"), os.path.join(fx, "b")

            def git(d, *g):
                return subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True).stdout.strip()

            def clone(d):
                subprocess.run(["git", "clone", "-q", os.path.join(fx, "o.git"), d], capture_output=True, check=True)
                for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "true"),
                             ("gpg.program", "false"), ("merge.autoStash", "true")):
                    git(d, "config", k, v)

            def run(what, board, d=a, sd="one"):
                try:
                    return claim(argparse.Namespace(dir=os.path.join(d, "flaky-scan", sd), what=what, board=board))
                except SystemExit as ex:
                    return 1, str(ex)

            def published(name, sd="one"):
                return json.loads(git(os.path.join(fx, "o.git"), "show", f"main:flaky-scan/{sd}/{name}"))

            def write(d, path, text):
                with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                    f.write(text)

            def compete(script, once=True):  # in clone b, just before a's push
                hook = os.path.join(a, ".git", "hooks", "pre-push")
                write(a, ".git/hooks/pre-push", "#!/bin/sh\n" + ("rm \"$0\"\n" if once else "") + "unset $(git rev-parse --local-env-vars)\n"
                      f"cd '{b}' && git pull -q --no-rebase origin main && {script} && git -c commit.gpgsign=false commit -qam other "
                      "&& git push -q origin main\n")
                os.chmod(hook, 0o755)
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", os.path.join(fx, "o.git")], check=True)
            clone(b)
            one, two = (os.path.join(b, "flaky-scan", n) for n in ("one", "two"))
            jdump(os.path.join(one, "scan.json"), {"repo": "o/r"})
            jdump(os.path.join(two, "scan.json"), {"repo": "o/r", "inherit_decisions_from": "one"})
            jdump(os.path.join(one, "causes.json"), {s: {"title": "T", "mechanism": "M", "evidence": [], "board": ""}
                                                      for s in ("c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8", "c9", "c10", "c11", "c12", "c13", "c14")})
            jdump(os.path.join(two, "causes.json"), {"c10": {"title": "T", "mechanism": "M", "board": "fix-42"},
                                                     "c11": {"title": "T", "mechanism": "M", "board": ""}})
            rows = [{"run_id": i, "job_id": i, "job": "Unit", "branch": "main", "workflow": "u.yml", "event": "push", "sha": f"s{i}",
                     "date": "2026-11-11", "key": k, "kind": "test", "section": "failure", "excerpt": "Idle timeout reached",
                     "component": None, "sig": sig_of("test", "Idle timeout reached")}
                    for i, k in enumerate(("N\\A::t", "N\\B::t", "N\\C::t", "N\\D::t", "N\\E::t", "N\\F::t", "N\\H::t", "N\\G::t"), 1)]
            eid = {r["key"][2]: f"{r['key']}#{r['sig']}" for r in rows}
            for d, rs in ((one, rows[:7]), (two, rows)):  # G is in two only
                write(d, "runs.jsonl", "".join(json.dumps({k: r[k] for k in ("run_id", "branch", "workflow", "event", "sha", "date")}
                                                          | {"conclusion": "failure", "failed_job_ids": [r["job_id"]],
                                                             "parsed_job_ids": [r["job_id"]]}) + "\n" for r in rs))
                put_failures(argparse.Namespace(dir=d), rs)
            jdump(os.path.join(one, "manual.json"), {eid["C"]: {"status": "triaged", "cause": "c1"},
                                                     eid["D"]: {"status": "triaged", "cause": "c8", "board": "fix-40"},
                                                     eid["F"]: {"status": "triaged", "cause": "c9"},
                                                     "y#0": {"status": "triaged", "cause": "c14"},
                                                     "old#0": {"status": "fixed", "cause": "c2", "board": "fix-44"}})
            jdump(os.path.join(two, "manual.json"), {eid["E"]: {"board": "fix-41"}, eid["H"]: {"status": "fixed", "board": "fix-46"},
                                                     "y#0": {"status": "triaged", "board": "fix-45"},
                                                     "x#0": {"status": "triaged", "cause": "c12", "board": "fix-43"}})
            write(b, "note.txt", "1\n")
            write(b, ".gitignore", "out/\n")
            git(b, "add", "-A")
            git(b, "-c", "commit.gpgsign=false", "commit", "-qm", "x")
            git(b, "push", "-q", "origin", "HEAD:main")
            clone(a)

            # another session's work in the shared checkout: edited, staged and untracked files
            write(a, "note.txt", "edited\n")
            write(a, "staged.txt", "staged\n")
            git(a, "add", "staged.txt")
            write(a, "new.txt", "new\n")
            dirty = git(a, "status", "--porcelain")
            c["a cause is claimed"] = run("c1", "fix-1") == (0, "claimed: c1 is fix-1") and published("causes.json")["c1"]["board"] == "fix-1"
            c["the commit: one file, its author, unsigned, no trailer"] = git(
                a, "log", "-1", "--format=%an <%ae>|%cn|%G?|%B", "--name-only", "origin/main").split() == (
                "t <t@example.org>|t|N|[A] one: fix-1 claims c1 flaky-scan/one/causes.json".split())
            c["an entry is claimed by its id"] = (run(eid["A"], "fix-2") == (0, f"claimed: {eid['A']} is fix-2")
                                                  and published("manual.json")[eid["A"]] == {"board": "fix-2"})
            c["other sessions' files are left as they were"] = (git(a, "status", "--porcelain") == dirty and git(
                a, "rev-parse", "HEAD") == git(a, "rev-parse", "origin/main") and git(a, "stash", "list") == "")
            tip = git(a, "rev-parse", "origin/main")
            c["already taken: a cause, an entry, a member, a sibling's entry"] = [
                run(*x) for x in (("c1", "fix-9"), ("A::t#", "fix-9"), ("C::t#", "fix-9"), (eid["A"], "fix-9", a, "two"))] == [
                (CLAIM_TAKEN, f"already taken: {w} is {i}") for w, i in (("c1", "fix-1"), (eid["A"], "fix-2"), (eid["C"], "fix-1"),
                                                                       (eid["A"], "fix-2"))]
            c["already taken: a cause whose open member has a record"] = run("c8", "fix-9") == (
                CLAIM_TAKEN, "already taken: c8 is fix-40")
            c["already taken in the directory that inherits: a cause, two members, an entry"] = [
                run(w, "fix-9") for w in ("c10", "c12", "c14", "E::t#")] == [(CLAIM_TAKEN, f"already taken: {w} is {i}") for w, i in (
                    ("c10", "fix-42"), ("c12", "fix-43"), ("c14", "fix-45"), (eid["E"], "fix-41"))]
            c["the same id again"] = [run(*x)[0] for x in (("c1", "fix-1"), (eid["A"], "fix-2"))] == [0, 0]
            c["refused: unknown, ambiguous, no regex, a member, the sibling's cause or entry, a record in use, a bad id"] = [
                (r[0], w in r[1]) for r, w in ((run("nope", "fix-9"), "no cause nope"), (run("::t#", "fix-9"), "got 7"),
                                               (run("[#", "fix-9"), "no regex"), (run("F::t#", "fix-9"), "belongs to cause c9 (one)"),
                                               (run("B::t#", "fix-9", a, "two"), "claim it there"),
                                               (run("c2", "fix-9", a, "two"), "claim it there"),
                                               (run("c11", "fix-9", a, "two"), "claim it there"),
                                               (run("c2", "fix-1"), "held by cause c1"), (run("c2", "fix-9\n"), "looks like"))] == [(1, True)] * 9
            c["none of these wrote anything"] = (git(b, "ls-remote", "origin", "main").split()[0], git(a, "rev-parse", "HEAD")) == (tip, tip)

            c["an entry only the inheriting directory has"] = run("G::t#", "fix-12", a, "two")[0] == 0 and published(
                "manual.json", "two")[eid["G"]] == {"board": "fix-12"}
            c["a closed decision of the inheriting directory does not block"] = run("H::t#", "fix-47")[0] == 0 and published(
                "manual.json")[eid["H"]] == {"board": "fix-47"}
            show, before = git_show, git(os.path.join(fx, "o.git"), "rev-parse", "main")
            globals()["git_show"] = lambda d, rev, n: None if n.endswith("one/manual.json") else show(d, rev, n)
            try:
                r = run("B::t#", "fix-10")
            finally:
                globals()["git_show"] = show
            c["a file of main that git cannot read stops it"] = (
                r[0], "cannot read" in r[1], git(os.path.join(fx, "o.git"), "rev-parse", "main")) == (1, True, before)
            compete("echo 2 > note2.txt && git add note2.txt")
            c["push rejected by an unrelated commit: claimed on top of it (a cause whose fixed member had a record)"] = run("c2", "fix-3")[0] == 0 and (
                published("causes.json")["c2"]["board"], git(a, "log", "-2", "--format=%s", "origin/main").split("\n")) == (
                "fix-3", ["[A] one: fix-3 claims c2", "other"])
            edit = "python3 -c \"import json;f='flaky-scan/one/{0}.json';d=json.load(open(f));d.setdefault({1!r},{{}})['board']='{2}';" \
                   "json.dump(d,open(f,'w'))\""
            compete(edit.format("causes", "c3", "fix-4"))
            before = git(a, "rev-parse", "HEAD")
            c["push rejected by a competing claim: a cause"] = run("c3", "fix-5") == (CLAIM_TAKEN, "already taken: c3 is fix-4")
            c["the losing claim is nowhere"] = (published("causes.json")["c3"]["board"], git(a, "rev-parse", "HEAD"),
                                                git(a, "status", "--porcelain")) == ("fix-4", before, dirty)
            compete(edit.format("causes", "c4", "fix-6"))
            c["push rejected by a claim of another cause: both kept"] = run("c5", "fix-7")[0] == 0 and [
                published("causes.json")[s]["board"] for s in ("c4", "c5")] == ["fix-6", "fix-7"]
            real, state = claim_git, {"push": 0, "lost": False}

            def fake(cwd, *g, **kw):  # a push that lands before git reads main, then one whose answer is lost
                if g[0] == "push" and not state["lost"]:
                    state["push"] += 1
                    if state["push"] == 1:
                        git(b, "pull", "-q", "--no-rebase", "origin", "main")
                        git(b, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "between")
                        git(b, "push", "-q", "origin", "main")
                    else:
                        state["lost"] = real(cwd, *g, **kw).returncode == 0
                        return subprocess.CompletedProcess(g, 128, "", "lost")
                if g[0] == "ls-remote" and state["lost"]:
                    return subprocess.CompletedProcess(g, 128, "", "no network")
                return real(cwd, *g, **kw)
            globals()["claim_git"] = fake
            try:
                r = run("B::t#", "fix-10")
            finally:
                globals()["claim_git"] = real
            c["a push between the read of main and ours is kept; a lost answer is not called unclaimed"] = (
                state["push"], r[0], "not known if claimed" in r[1], git(os.path.join(fx, "o.git"), "log", "-2", "--format=%s", "main")) == (
                2, 1, True, f"[A] one: fix-10 claims {eid['B']}\nbetween")
            compete("date +%N >> note2.txt", once=False)
            r = run("c6", "fix-8")
            c["attempts are bounded"] = r[0] == 1 and f"{PUSH_ATTEMPTS} attempts" in r[1] and not published("causes.json")["c6"]["board"]
            write(a, ".git/hooks/pre-push", "#!/bin/sh\necho not allowed >&2\nexit 1\n")
            r = run("c6", "fix-8")
            c["a push refused for another reason stops at once"] = r[0] == 1 and "not allowed" in r[1]
            os.unlink(os.path.join(a, ".git", "hooks", "pre-push"))

            # checkouts main cannot be merged into: the claim is published, the checkout stays as it is
            git(a, "stash", "-q", "-u")
            git(a, "stash", "drop", "-q")
            git(a, "pull", "-q", "origin", "main")
            write(a, "flaky-scan/one/causes.json", "{}\n")
            r = run("c6", "fix-8")
            c["the file itself is being edited: kept, and said"] = (r[0], "not updated" in r[1], open(os.path.join(
                a, "flaky-scan/one/causes.json")).read(), published("causes.json")["c6"]["board"]) == (0, True, "{}\n", "fix-8")
            git(a, "-c", "commit.gpgsign=false", "commit", "-qam", "conflicting")
            head = git(a, "rev-parse", "HEAD")
            r = run("c7", "fix-9")
            c["a branch with its own commit: neither published nor merged"] = (
                r[0], "commits of its own" in r[1], git(a, "rev-parse", "HEAD"), git(a, "status", "--porcelain"), os.path.exists(
                    os.path.join(a, ".git", "MERGE_HEAD"))) == (0, True, head, "", False) and (
                published("causes.json")["c7"]["board"] == "fix-9" and "conflicting" not in git(a, "log", "--format=%s", "origin/main"))
            git(a, "checkout", "-qb", "worker", "origin/main~1")
            head, lock = git(a, "rev-parse", "HEAD"), os.path.join(a, ".git", "index.lock")
            write(a, ".git/index.lock", "")
            r = run(eid["B"], "fix-10")
            os.unlink(lock)
            c["another git process holds the index: the checkout stays as it is, no merge half done"] = (
                r[0], r[1].endswith("index.lock': File exists."), git(a, "rev-parse", "HEAD"), git(a, "status", "--porcelain"),
                os.path.exists(os.path.join(a, ".git", "MERGE_HEAD"))) == (0, True, head, "", False)
            c["a worktree branch behind main is fast-forwarded"] = (
                run(eid["B"], "fix-10") == (0, f"claimed: {eid['B']} is fix-10 (already on main)")
                and git(a, "rev-parse", "worker") == git(a, "rev-parse", "origin/main"))
            git(a, "checkout", "-q", "--detach", "origin/main")
            head, r = git(a, "rev-parse", "HEAD"), run("c13", "fix-13")
            c["a detached HEAD (a rebase, say) stays where it is"] = (r[0], "detached HEAD" in r[1], git(a, "rev-parse", "HEAD"),
                                                                    published("causes.json")["c13"]["board"]) == (0, True, head, "fix-13")
            git(a, "config", "--unset", "user.email")
            os.environ["EMAIL"] = "guessed@example.org"
            r = run("c9", "fix-11")
            c["no commit identity: refused"] = r[0] == 1 and "commit-tree failed" in r[1] and not published("causes.json")["c9"]["board"]
    finally:
        os.environ.clear()
        os.environ.update(old)
        REPO = repo
        apply_parser_config(cfg)
    return c


def selftest_close():
    """`close` in a clone of a throwaway bare repository, with a fake `gh`: {check: passed}. Directory `two` takes `one`'s
    decisions, `other` scans another repository. How the commit is built and pushed: selftest_claim."""
    global REPO
    c = {}
    repo, cfg, old, real_gh = REPO, dict(CFG), dict(os.environ), gh
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[k]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    pulls = {11: ("7.4", "2026-12-10"), 12: ("7.4", "2026-12-10"), 13: ("7.4", None), 14: ("8.2", "2026-12-11"), 15: ("8.2", "2026-12-12")}

    def fake_gh(path):
        n = int(path.rsplit("/", 1)[1])
        if n not in pulls:
            raise RuntimeError("HTTP 403")
        base, day = pulls[n]
        return json.dumps({"number": n, "state": "closed", "merged_at": day and day + "T10:00:00Z", "base": {"ref": base},
                           "merge_commit_sha": f"{n:x}" * 40})

    def fixed(n, commits=None):
        base, day = pulls[n]
        return {"pr": n, "merged_at": day + "T10:00:00Z", "commits": commits or {base: (f"{n:x}" * 40)[:11]}}
    try:
        globals()["gh"] = fake_gh
        with tempfile.TemporaryDirectory() as fx:
            a, here, bare = os.path.join(fx, "a"), os.path.join(fx, "a", "flaky-scan"), os.path.join(fx, "o.git")

            def git(d, *g):
                return subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True).stdout.strip()

            def write(path, text):
                os.makedirs(os.path.dirname(os.path.join(a, path)), exist_ok=True)
                with open(os.path.join(a, path), "w", encoding="utf-8") as f:
                    f.write(text)

            def run(*ids, **opt):
                ns = argparse.Namespace(**{**dict.fromkeys(("others", "pr", "also", "log", "log_file", "fixed_by", "merged_at",
                                                            "fix_commit", "list")), "ids": list(ids), **opt})
                try:
                    return close(ns, here)
                except SystemExit as ex:
                    return "exit", [str(ex)]

            def show(path):
                return git(bare, "show", f"main:{path}")

            def entry(d, k):
                return json.loads(show(f"flaky-scan/{d}/manual.json"))[ids[k]]
            sig = sig_of("test", "Idle timeout reached")
            ids = {k: f"N\\{k}::t#{sig}" for k in "ABCDEFGHIJKLMO"}

            def state(d, scan, manual, causes, failures):
                for n, x in (("scan", scan), ("manual", {ids[k]: m for k, m in manual.items()}), ("causes", causes)):
                    jdump(os.path.join(here, d, f"{n}.json"), x)
                rows = [{"run_id": i, "job_id": i, "job": "Unit", "branch": b, "workflow": "u.yml", "event": "push", "sha": f"s{i}",
                         "date": day, "key": f"N\\{k}::t", "kind": "test", "section": "failure", "excerpt": "Idle timeout reached",
                         "component": None, "sig": sig} for i, (k, b, day) in enumerate(failures, 1)]
                write(f"flaky-scan/{d}/runs.jsonl", "".join(json.dumps({k: r[k] for k in (
                    "run_id", "branch", "workflow", "event", "sha", "date")}) + "\n" for r in rows))
                put_failures(argparse.Namespace(dir=os.path.join(here, d)), rows)
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
            subprocess.run(["git", "clone", "-q", bare, a], capture_output=True, check=True)
            for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "false")):
                git(a, "config", k, v)
            prop = {"status": "fix-proposed"}
            state("one", {"repo": "o/r", "out_of_scope_branches": ["5.4"]}, {
                "A": {**prop, "board": "fix-1", "notes": "kept"}, "B": {"status": "triaged", "board": "fix-1", "notes": "covered by fix-1"},
                "C": {**prop, "cause": "c2"}, "D": {**prop, "cause": "c2", "notes": "test part: fix-2-82"},
                "E": {**prop, "board": "fix-3"},
                "F": {**prop, "board": "fix-4", "regressed_runs": [9], "fixed_by": {"pr": 5, "commits": {"6.4": "aaaaaaaaaaa"}}},
                "G": {"status": "triaged", "board": "fix-4"}, "H": {"status": "triaged", "board": "fix-4"},
                "I": {**prop, "board": "fix-5"}, "J": {**prop, "cause": "c6"},
                "K": {**prop, "cause": "c7", "notes": "test part: fix-7-82"}, "L": {**prop, "board": "fix-2-82"}, "M": {**prop, "board": "fix-8"},
                "O": {"status": "fixed", "cause": "c2"}},  # as recorded before fixed_by, or by hand: nothing to say
                {"c1": {"board": "fix-1"}, "c2": {"board": "fix-2"}, "c6": {"board": "fix-6"}, "c7": {"board": "fix-7"}},
                [("A", "7.4", "2026-12-10"), ("F", "7.4", "2026-12-01"), ("G", "7.4", "2026-12-20"), ("H", "5.4", "2026-12-20")])
            state("two", {"repo": "O/R", "inherit_decisions_from": "one"}, {"A": {**prop, "cause": "c1"}, "H": {"status": "wontfix"}}, {}, [
                ("F", "7.4", "2026-12-13"), ("H", "7.4", "2026-12-20")])
            state("other", {"repo": "x/y"}, {"A": {**prop, "board": "fix-1"}, "M": {**prop, "board": "fix-8"}}, {}, [])
            jdump(os.path.join(here, "pull-requests.json"), {
                "fix-1": "o/r#11", "fix-2": "o/r#12", "fix-2-82": "o/r#15", "fix-3": "o/r#13", "fix-4": "o/r#14",
                "fix-5": "https://gitlab.example.org/o/r/-/merge_requests/77", "fix-6": "o/r#99"})
            write("log/FIXES.md", "# Log\n\n| Id | Notes |\n|---|---|\n| fix-10 | x |\n| fix-2-82 | y |\n| fix-2 | y |\n| fix-0 | z |\n\nend\n")
            git(a, "add", "-A")
            git(a, "commit", "-qm", "x")
            git(a, "push", "-q", "origin", "HEAD:main")
            git(a, "fetch", "-q")

            every = ["fix-0", "fix-1", "fix-2", "fix-2-82", "fix-3"]
            c["--list: open entries, two records of one cause, no log row"] = run(*every, list=True) == ("not closed: 4 of 5", [
                "fix-1: entries fix-proposed: 3, no fix-log row",
                "fix-2: entries to attribute to fix-2 or fix-2-82 (--also): 2",
                "fix-2-82: entries fix-proposed: 1, entries to attribute to fix-2 or fix-2-82 (--also): 2",
                "fix-3: entries fix-proposed: 1, no fix-log row"])
            write("mine.txt", "m\n")
            hook = os.path.join(a, ".git", "hooks", "pre-push")  # another session edits the same file just before the push
            write(".git/hooks/pre-push", f"#!/bin/sh\nrm \"$0\"\nunset $(git rev-parse --local-env-vars)\ngit clone -q '{bare}' '{fx}/b' && "
                  f"cd '{fx}/b' && sed -i 's/covered by fix-1/covered, edited/' flaky-scan/one/manual.json && "
                  "git -c user.name=b -c user.email=b@example.org commit -qam other && git push -q origin main\n")
            os.chmod(hook, 0o755)
            line, notes = run("fix-1", log="| fix-1 | merged |", log_file="log/FIXES.md")
            c["closed: own board, cause, the directory that inherits"] = (line, entry("one", "A"), entry("two", "A")) == (
                "closed: fix-1 (o/r#11, entries: 2)", {"status": "fixed", "board": "fix-1", "notes": "kept", "fixed_by": fixed(11)},
                {"status": "fixed", "cause": "c1", "fixed_by": fixed(11)})
            c["another status and another repository: left and named"] = (sorted(notes), entry("one", "B")["status"], entry(
                "other", "A")["status"]) == ([f"left open, other scans x/y, not o/r: {ids['A']}", f"left open, triaged: one {ids['B']}"],
                                             "triaged", "fix-proposed")
            c["another session's edit of the same file is kept"] = entry("one", "B")["notes"] == "covered, edited"
            c["one commit, no pull request in its message; the checkout's own file left"] = (
                git(bare, "log", "-1", "--format=%B|%G?", "main"), git(bare, "show", "--name-only", "--format=", "main").split(),
                git(a, "status", "--porcelain")) == ("[A] fix-1 closed\n|N", ["flaky-scan/one/manual.json", "flaky-scan/two/manual.json",
                                                                             "log/FIXES.md"], "?? mine.txt")
            c["log row in id order"] = [x for x in LOG_ROW.findall(show("log/FIXES.md"))] == ["fix-10", "fix-2-82", "fix-2", "fix-1", "fix-0"]
            tip = git(bare, "rev-parse", "main")
            c["closing again changes nothing"] = run("fix-1", log="| fix-1 | again |", log_file="log/FIXES.md")[0].startswith(
                "nothing to close") and git(bare, "rev-parse", "main") == tip
            line, notes = run("fix-2")
            c["two records of one cause: nothing guessed"] = (line, notes, git(bare, "rev-parse", "main")) == (
                "not closed: fix-2 (o/r#12, entries: 0)", [f"left open, fix-2 or fix-2-82? (--also): one {ids[k]}" for k in "CD"], tip)
            c["--with, and an entry's note, name the other record too"] = run("fix-6", others=["fix-6-82"], pr="o/r#11")[1][0].endswith(
                f"fix-6 or fix-6-82? (--also): one {ids['J']}") and run("fix-7", list=True)[1] == [
                "fix-7: entries to attribute to fix-7 or fix-7-82 (--also): 1, no fix-log row"]
            c["an entry with its own record is closed though the fix has two"] = run("fix-2-82", pr="o/r#15")[0].endswith("entries: 1)") and (
                entry("one", "L")["fixed_by"] == fixed(15))
            run("fix-2", also="C::t")
            run("fix-2", also="D::t")
            c["fixed by the other pull request alone: said"] = run("fix-2-82")[1] == [
                f"fixed by #12 only (--also if it needed o/r#15 too): one {ids[k]}" for k in "CD"]
            run("fix-2-82", also="C::t")
            c["--also attributes them, an entry takes both commits"] = (entry("one", "C")["fixed_by"], entry("one", "D")["fixed_by"]) == (
                fixed(12, {"7.4": "ccccccccccc", "8.2": "fffffffffff"}), fixed(12)) and run(*every[2:4], list=True)[0] == "not closed: 0 of 2"
            r = run("fix-2-82", also="C::t", fixed_by=16, merged_at="2026-12-12", fix_commit=["7.4=" + "d" * 40])
            c["a second commit for one branch is refused, the same request's is not"] = "already has the fix" in r[1][0] and run(
                "fix-2", also="C::t", fixed_by=12, merged_at="2026-12-10", fix_commit=["7.4=" + "d" * 40])[0].startswith("nothing to close")
            c["not merged: refused, --pr names the replacement"] = "not merged" in run("fix-3")[1][0] and run("fix-3", pr="o/r#14")[
                0].startswith("closed: fix-3 (o/r#14") and entry("one", "E")["fixed_by"] == fixed(14)
            r = run("fix-4", also="[GH]::t")
            c["--also refuses what failed after the merge, out-of-scope branches apart"] = (
                r[0] == "exit" and ids["G"] in r[1][0] and ids["H"] not in r[1][0] and entry("one", "F")["status"] == "fix-proposed")
            line, notes = run("fix-4", also="H::t")
            c["a reopened entry takes the new fix only; a late failure of an inherited copy is named"] = (
                entry("one", "F"), f"failed after the merge, last on 2026-12-13: two {ids['F']}" in notes, entry("one", "H")["status"]) == (
                {"status": "fixed", "board": "fix-4", "fixed_by": fixed(14)}, True, "fixed")
            r = run("fix-5")
            run("fix-5", fixed_by=3649, merged_at="2026-12-11T00:00:00Z", fix_commit=["main=" + "b" * 40], log="# New\n\n| Id |\n|---|\n| fix-5 |",
                log_file="new/FIXES.md")
            c["GitLab: the issue number is required, never the merge request's"] = "issue number" in r[1][0] and entry("one", "I")[
                "fixed_by"] == {"pr": 3649, "merged_at": "2026-12-11T00:00:00Z", "commits": {"main": "b" * 11}}
            c["a fix log that does not exist is created"] = show("new/FIXES.md") == "# New\n\n| Id |\n|---|\n| fix-5 |"
            tip = git(bare, "rev-parse", "main")
            bad = [("cannot be read", run("fix-6")), ("has no fix-7", run("fix-7")), ("no board record", run("x")),
                   ("goes with one id", run("fix-1", "fix-2", also="x")), ("go together", run("fix-1", log="| fix-1 |")),
                   ("no table row", run("fix-6", log="| fix-9 |", log_file="a.md")), ("private text", run(
                       "fix-6", log="| fix-6 | trig_abcdefghijkl |", log_file="a.md")), ("path from", run("fix-6", log="| fix-6 |", log_file="../a.md")),
                   ("BRANCH=SHA", run("fix-6", fixed_by=1, merged_at="2026-12-01", fix_commit=["x"])), ("no other entry", run("fix-1", also="zz")),
                   ("ISO 8601", run("fix-6", fixed_by=1, merged_at="yesterday")), ("no regex", run("fix-3", also="[")),
                   ("go together", run("fix-6", fixed_by=1)), ("--pr says which", run("fix-8", fixed_by=1, merged_at="2026-12-01")),
                   ("whole text of a new file", run("fix-1", log="| fix-1 |", log_file="lgo/FIXES.md"))]
            c["refused, nothing written"] = [w for w, r in bad if r[0] != "exit" or w not in r[1][0]] == [] and git(bare, "rev-parse", "main") == tip
            pulls[99] = ("7.4", "2026-12-10")
            c["release, fix-states"] = selftest_release(a, here, bare, git, ids) == []
            c["several ids, one commit"] = run("fix-6", "fix-4")[0] == "closed: fix-6 (o/r#99, entries: 1), fix-4 (o/r#14, entries: 0)" and git(
                bare, "log", "-1", "--format=%s", "main") == "[A] fix-6, fix-4 closed"
    finally:
        globals()["gh"] = real_gh
        os.environ.clear()
        os.environ.update(old)
        REPO = repo
        apply_parser_config(cfg)
    return c


def holds_checks(here, bare, git, said):
    """`holds` in selftest_release's repository, whose directories `rel` and `heir` scan p/q: {check: passed}."""
    c = {}

    def holds(*docs):
        path = os.path.join(os.path.dirname(bare), "repos.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("a notice\n" + "".join(json.dumps({"id": "x", "data": d}) + "\n" for d in docs))
        return said(write_holds, repos=path)

    def text(d):
        return git(bare, "show", f"main:flaky-scan/{d}/scan.json")

    def tip():
        return git(bare, "rev-parse", "main")
    free = {"repo": "p/q", "hold_at": "", "hold_reason": ""}
    held = {"repo": "p/q", "hold_at": "2026-12-26T10:00:00.123Z", "hold_reason": "SECRET why"}
    bare_repo = {"repo": "p/none", "hold_at": "2026-12-20T10:00:00Z"}
    before = {d: text(d) for d in ("rel", "heir")}
    start = tip()
    c["holds: nothing on hold, no commit"] = holds(free) == ("holds: up to date", []) and tip() == start
    line, notes = holds(held, bare_repo)
    c["holds: every directory of the repository, first key, one commit"] = line.startswith("holds: 2 directories put on hold, 0 resumed") and all(
        next(iter(json.loads(text(d)).items())) == ("on_hold", "2026-12-26") for d in before) and git(bare, "rev-parse", "main^") == start
    c["holds: each one named, with no scan directory too"] = notes == [
        "on hold: p/none since 2026-12-20 (no scan directory)", "on hold: p/q since 2026-12-26 (heir, rel)"]
    c["holds: the reason stays out"] = "SECRET" not in line + "".join(notes) + git(bare, "show", "main")
    on = tip()
    c["holds: again, no commit"] = holds(held)[0] == "holds: up to date" and tip() == on
    c["holds: no document read, or no time in it: the flag stays"] = [holds({"repo": "p/other"}), holds(
        {"repo": "p/other"}, dict(held, hold_at="soon"))] == [("holds: up to date", [
            "on hold: p/q since 2026-12-26 (heir, rel)", f"left as it is, {w}: p/q"]) for w in (
            "no board document read", "hold_at is not a UTC time")] and tip() == on
    c["holds: no document at all is refused"] = holds()[0] == "exit" and tip() == on
    c["holds: resumed, every byte as before"] = holds(free)[0].startswith("holds: 0 directories put on hold, 2 resumed") and {
        d: text(d) for d in before} == before
    c["holds: one line, or a hand-kept layout"] = all(with_hold(with_hold(x, "2026-12-26"), "") == x for x in (
        '{"repo": "a/b", "until": "x"}\n', '{\n "stack": "s",\n   "repo": "a/b"\n}\n', '{\n\t"repo": "a/b"\n}'))
    return c


def selftest_release(a, here, bare, git, ids):
    """`release` and `fix-states` in selftest_close's repository, before its last check: [failed check]. Adds directories `rel`
    and `heir`, which takes its decisions, and removes them."""
    c, e = {}, {k: ids[k] for k in "ABCDEFG"}

    def show(path):
        return json.loads(git(bare, "show", f"main:flaky-scan/{path}"))

    def said(f, **kw):
        try:
            return f(argparse.Namespace(**kw), here)
        except SystemExit as ex:
            return "exit", [str(ex)]

    def rel(i, **kw):
        return said(release, **{"id": i, "why": "no  repro\nfound", "branch": None, "log": None, "log_file": None, **kw})
    for d, scan, manual, causes in (
            ("rel", {"repo": "p/q"}, {
                e["A"]: {"status": "fix-proposed", "cause": "leak", "board": "zz-1", "notes": "kept"},
                e["B"]: {"status": "triaged", "cause": "leak"}, e["C"]: {"status": "fixed", "cause": "leak", "board": "zz-1"},
                e["D"]: {"status": "fix-proposed", "board": "zz-1"}, e["E"]: {"status": "wontfix", "board": "zz-1"},
                e["F"]: {"status": "triaged", "cause": "leak", "board": "zz-1-82"}, e["G"]: {"status": "triaged", "board": "zz-2"},
                ids["H"]: {"status": "triaged", "board": "zz-9"}},
                {"leak": {"title": "t", "mechanism": "m", "board": "zz-1", "evidence": ["seen"]}, "other": {"board": "zz-2"}}),
            ("heir", {"repo": "p/q", "inherit_decisions_from": "rel"}, {e["A"]: {"status": "triaged", "cause": "leak"}}, {})):
        for n, x in (("scan", scan), ("manual", manual), ("causes", causes)):
            jdump(os.path.join(here, d, f"{n}.json"), x)
    git(a, "add", "flaky-scan")
    git(a, "commit", "-qm", "rel")
    git(a, "push", "-q", "origin", "HEAD:main")
    line, notes = rel("zz-1", branch="me:fix-x")
    man, cs, heir = show("rel/manual.json"), show("rel/causes.json"), show("heir/manual.json")
    text = r"\d{4}-\d\d-\d\d: earlier attempt zz-1 \(branch me:fix-x\), released: no repro found"
    c["released"] = line == "released: zz-1 (causes: 1, entries: 4)"
    c["the cause: record off, evidence added"] = cs["leak"]["board"] == "" and cs["leak"]["evidence"][0] == "seen" and bool(
        re.fullmatch(text, cs["leak"]["evidence"][1])) and cs["other"] == {"board": "zz-2"}
    c["open entries: record off, triaged, notes kept"] = ["board" in man[e[k]] for k in "ABD"] == [False] * 3 and {
        man[e[k]]["status"] for k in "ABD"} == {"triaged"} and bool(re.fullmatch("kept\n" + text, man[e["A"]]["notes"]))
    c["closed entries and other records untouched"] = [man[e[k]] for k in "CEFG"] == [
        {"status": "fixed", "cause": "leak", "board": "zz-1"}, {"status": "wontfix", "board": "zz-1"},
        {"status": "triaged", "cause": "leak", "board": "zz-1-82"}, {"status": "triaged", "board": "zz-2"}]
    c["a directory that inherits the cause"] = bool(re.fullmatch(text, heir[e["A"]]["notes"]))
    c["said: no cause, another record"] = notes == [f"no cause, so no card in To fix (annotate --cause): rel {e['D']}",
                                                    f"still held by zz-1-82: rel {e['F']}"]
    c["one commit"] = git(bare, "log", "-1", "--format=%s", "main") == "[A] zz-1 released"
    c["claim refused while another record holds a member"] = claim(argparse.Namespace(
        dir=os.path.join(here, "rel"), what="leak", board="zz-3"))[0] == CLAIM_TAKEN
    rel("zz-1-82")
    c["then claimed again"] = claim(argparse.Namespace(dir=os.path.join(here, "rel"), what="leak", board="zz-3")) == (0, "claimed: leak is zz-3")
    tip = git(bare, "rev-parse", "main")
    c["releasing again changes nothing"] = rel("zz-1")[0].startswith("nothing to release") and git(bare, "rev-parse", "main") == tip
    c["refused"] = [w for w, r in (("no board record", rel("leak")), ("--why", rel("zz-2", why=" ")), ("private text", rel(
        "zz-2", why="trig_abcdefghijkl")), ("go together", rel("zz-2", log="| zz-2 |"))) if r[0] != "exit" or w not in r[1][0]] == []

    def states(x):
        path = os.path.join(os.path.dirname(bare), "records.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(x)
        return said(write_fix_states, records=path)

    def full(stages):
        return json.dumps({i: x if isinstance(x, dict) else {"stage": x} for i, x in stages.items()})
    board = {**{i: "merged" for i in show("pull-requests.json")}, "zz-1": "dropped", "zz-3": "already-open", "zz-9": "dropped"}
    lines = "\n".join(["a notice", *(json.dumps({"id": i, "data": {"stage": x, "note": "n"}}) for i, x in board.items())])
    c["states written, coarse, every record"] = states(lines) == (
        f"fix-states: {len(board)} records written", ["ended (dropped), entries still open: zz-9 (1)"]) and show("fix-states.json")[
        "states"] == dict(sorted(board.items()))
    some = next(iter(show("pull-requests.json")))
    line, notes = states(full({**board, some: {"stage": "created", "draft": True}, "zz-3": {
        "stage": "already-open", "other_pr_url": "https://github.com/p/q/pull/4"}, "zz-9": {"stage": "created", "other_pr_url": "https://github.com/p/q/pull/5"}}))
    x = show("fix-states.json")
    c["a draft, someone else's open pull request, a record whose pull request has no line"] = (
        x["states"][some], x["theirs"], [n.split(":")[1] for n in notes]) == ("draft", {"zz-3": "p/q#4"}, [" zz-9 (created)"])
    c["a stage before the pull request is wip"] = states(full({**board, "zz-3": "green"}))[0].endswith("written") and show(
        "fix-states.json")["states"]["zz-3"] == "wip"
    states(full(board))
    tip = git(bare, "rev-parse", "main")
    c["same states, same day: no commit"] = states(full(board))[0] == "fix-states: up to date" and git(bare, "rev-parse", "main") == tip
    c["states refused"] = [w for w, r in (
        ("zz-1 missing", states(full({k: v for k, v in board.items() if k != "zz-1"}))), ("zz-1 (lost)", states(full(
            {**board, "zz-1": "lost"}))), ("no board record", states("nothing")), ("no board record", states(json.dumps(board)))) if r[0] != "exit" or w not in r[1][0]] == []
    c.update(holds_checks(here, bare, git, said))
    git(a, "pull", "-q", "--no-rebase", "origin", "main")
    git(a, "rm", "-rq", "flaky-scan/rel", "flaky-scan/heir", "flaky-scan/fix-states.json")
    git(a, "commit", "-qm", "rel gone")
    git(a, "push", "-q", "origin", "HEAD:main")
    bad = [k for k, ok in c.items() if not ok]
    if bad:
        print(f"FAIL release: {bad}", file=sys.stderr)
    return bad


def selftest_subject_kind():
    """Cases of a subject that is not Class::method outside a deprecation or notice section, stored with kind
    `deprecation` before 2026-12-15: the kind it is read with, and its class: {check: passed}."""
    import contextlib
    import io
    c = {}
    eq = "Failed asserting that string matches format description."
    rows = [("src/X/send.phpt", "failure", eq), ("N/XTest", "error", "Failed to remove directory /tmp/XTest"),
            ("src/X/Store.php:40", "error", "mkdir(): File exists"),
            ("vendor/l/Old.php:12", "warning", "Declaration of Old::run() should either be compatible with Base::run(): void"),
            ("vendor/l/New.php:3", "deprecation", "Method x() is deprecated")]
    as_test, as_deprecation = {k for k, _, _ in rows[:3]}, {k for k, _, _ in rows[3:]}
    with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
        ns = argparse.Namespace(dir=sd, repo=None)
        jdump(os.path.join(sd, "scan.json"), {})
        jdump(os.path.join(sd, "manual.json"), {})
        recs = [{"run_id": i, "job_id": i * 10, "job": "Unit", "branch": "main", "workflow": "u.yml", "event": "push",
                 "sha": f"s{i}", "date": f"2026-11-0{i}", "key": k, "kind": "deprecation", "section": s, "excerpt": x,
                 "component": "src/X"} for i, (k, s, x) in enumerate(rows, 1)]
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps({k: r[k] for k in ("run_id",) + RUN_FIELDS if k in r}) + "\n" for r in recs)
        put_failures(ns, [dict(r, sig=sig_of("deprecation", r["excerpt"])) for r in recs])
        kinds = {r["key"]: r["kind"] for r in load_failures(ns)}
        c["read: a stored .phpt, test class or PHP warning at file:line of kind deprecation is read as test"] = all(
            kinds.get(k) == "test" for k in as_test)
        c["read: deprecation wording or section keeps kind deprecation"] = all(
            kinds.get(k) == "deprecation" for k in as_deprecation)
        c["id: key#sig unchanged"] = sig_of("test", eq) == sig_of("deprecation", eq)
        cmd_classify(ns)
        bl = jload(os.path.join(sd, "out", "backlog.json"))
        reasons = {e["key"]: e.get("reason") for e in bl.values()}
        c["classify: reason deprecation only on the deprecation ones"] = (
            {k for k, r in reasons.items() if r == "deprecation"} == as_deprecation)
    return c


def selftest_suggested():
    """Cases of the suggested verdicts (rules T and D, accept-suggested) on a synthetic state dir and git clone:
    {case group: {check: passed}}."""
    import contextlib
    import io
    out = {g: {} for g in ("suggest_scope", "suggest_t", "suggest_d", "suggest_fields", "accept_suggested",
                           "suggest_both")}
    d = out["suggest_d"]
    family = {
        "class, interface, trait or enum not found": ('Interface "App\\Contract" not found', 'Trait "App\\T" not found'),
        "undefined function, method or constant": ("Call to undefined method App\\Foo::bar()",
                                                   "Undefined constant App\\Foo::BAR"),
        "unknown named parameter or too few arguments": ("Unknown named parameter $limit",
                                                         "Too few arguments to function App\\Foo::__construct(), 1 passed"),
        "type error": ("TypeError: App\\Foo::bar(): Argument #1 ($id) must be of type int, string given",),
        "invalid enum value": ('"draft" is not a valid backing value for enum App\\Status',),
        "missing table or column": ("SQLSTATE[42S02]: Base table or view not found: 1146 Table 'db.t' doesn't exist",
                                    "SQLSTATE[42S22]: Column not found: 1054 Unknown column 'x'"),
        "PHP or SQL syntax error": ('syntax error, unexpected token "}"', "SQLSTATE[42000]: Syntax error or access "
                                    "violation: 1064 You have an error in your SQL syntax"),
    }
    for label, texts in family.items():
        for t in texts:
            got = suggest_d([{"excerpt": t}], SUGGEST_REAL_PATTERNS)
            d[f"{label}: {t[:40]}"] = bool(got) and label in got["evidence"]
    for t in ("Failed asserting that false is true.", 'Failed asserting that 3 is not of expected type "string".',
              "Expected status code 200 but received 500.", "TypeError: Cannot read properties of undefined (reading 'x')"):
        d[f"no D: {t[:40]}"] = suggest_d([{"excerpt": t}], SUGGEST_REAL_PATTERNS) is None
    d["every failure must match"] = suggest_d([{"excerpt": "Undefined constant X"}, {"excerpt": "Failed asserting"}],
                                              SUGGEST_REAL_PATTERNS) is None

    eng, eq = "Call to undefined function App\\helper()", "Failed asserting that two strings are equal."
    http500 = "Expected status code 200 but received 500. Error: Undefined constant App\\Foo::BAR"

    def rec(rid, job, key, branch, sha, excerpt, base=None, kind="test"):
        r = {"run_id": rid, "job_id": job, "job": "Unit", "branch": branch, "workflow": "u.yml",
             "event": "pull_request" if base else "push", "sha": sha, "date": f"2026-11-0{rid % 9 + 1}", "key": key,
             "kind": kind, "section": "failure", "excerpt": excerpt, "component": "src/X"}
        return dict(r, base=base) if base else r

    with tempfile.TemporaryDirectory() as fx, contextlib.redirect_stderr(io.StringIO()) as err:
        repo = os.path.join(fx, "clone")

        def git_(*argv):
            return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                   "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *argv],
                                  check=True, capture_output=True, text=True).stdout.strip()

        def commit(branch, start, files):
            if start:
                git_("checkout", "-q", "-B", branch, start)
            for f_, body in files.items():
                os.makedirs(os.path.dirname(os.path.join(repo, f_)), exist_ok=True)
                with open(os.path.join(repo, f_), "w", encoding="utf-8") as f:
                    f.write(body)
            git_("add", "-A")
            git_("commit", "-q", "-m", branch)
            return git_("rev-parse", "HEAD")[:10]
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
        base = commit("main", None, {f"src/{n}.php": n for n in ("A", "B", "C", "P", "Q", "x")})
        c1 = commit("feat", base, {"src/A.php": "a1", "src/B.php": "b1"})
        c1b = commit("feat", c1, {"src/z.php": "z"})
        c2 = commit("feat2", base, {"src/x.php": "x2"})
        c3 = commit("feat2", c2, {"src/C.php": "c3"})
        c4 = commit("other", base, {"src/y.php": "y"})
        c5 = commit("featp", base, {"src/P.php": "p5"})
        commit("proj", base, {"src/Q.php": "q1"})
        c6 = commit("step", "proj", {"src/s.php": "s"})
        sd = os.path.join(fx, "state")
        os.makedirs(sd)
        recs = [rec(1, 11, "A::t", "o:feat", c1, eng, "main"), rec(1, 12, "B::t", "o:feat", c1, eq, "main"),
                rec(2, 21, "C::t", "o:feat2", c2, eq, "main"), rec(3, 31, "C::t", "o:feat2", c3, eq, "main"),
                rec(5, 51, "P::t", "feature/p", c5, eq), rec(7, 71, "Q::t", "o:step", c6, eq, "proj"),
                rec(41, 411, "S1::t", "o:s1", "41", eng), rec(42, 421, "S2::t", "o:s2", "42", eng),
                rec(43, 431, "S3::t", "o:s3", "43", eng), rec(44, 441, "FATAL x", "o:s4", "44", eng, kind="fatal"),
                rec(45, 451, "S5::t", "main", "45", eng), rec(46, 461, "S6::t", "o:s6a", "46", eng),
                rec(47, 471, "S6::t", "o:s6b", "47", eng), rec(48, 481, "X::t", "o:x", "48", "Widget registry mismatch"),
                rec(52, 521, "H::t", "o:h", "52", http500),
                rec(53, 531, "H2::t", "o:h2", "53", "Expected status code 200 but received 500.")]

        def write(rows):
            with open(os.path.join(sd, "failures.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r) + "\n" for r in rows)
        write(recs)
        scan_ = {"suggest_real_patterns": [["Widget registry mismatch", "widget registry mismatch"]]}
        jdump(os.path.join(sd, "scan.json"), scan_)
        sid = lambda key, ex: f"{key}#{sig_of('test', ex)}"
        jdump(os.path.join(sd, "manual.json"), {sid("S2::t", eng): {"status": "triaged"},
                                                 sid("S3::t", eng): {"classification_override": "flaky"}})
        ns, nr = argparse.Namespace(dir=sd, repo=None), argparse.Namespace(dir=sd, repo=repo)

        def bl():
            return jload(os.path.join(sd, "out", "backlog.json"))

        def rules(key):
            e = next(e for e in bl().values() if e["key"] == key)
            return [s["rule"] for s in e.get("suggested") or []]

        def man(key):
            return next((v for k, v in (jload(os.path.join(sd, "manual.json"), {}) or {}).items()
                         if k.split("#")[0] == key), {})
        cmd_classify(ns)
        sc = out["suggest_scope"]
        sc["status new, class unknown, kind test, one feature branch: D"] = rules("S1::t") == ["D"]
        sc["status triaged: none"] = rules("S2::t") == []
        sc["class flaky (override): none"] = rules("S3::t") == []
        fatal = next(e for e in bl().values() if e["key"] == "FATAL x")
        sc["kind fatal, class unknown: none"] = rules("FATAL x") == [] and fatal["classification"] == "unknown"
        sc["a maintained branch: none"] = rules("S5::t") == []
        sc["two branches: none"] = rules("S6::t") == []
        d["scan.json suggest_real_patterns"] = (rules("X::t") == ["D"]
                                                and "widget registry mismatch" in bl()[sid("X::t", "Widget registry mismatch")]["suggested"][0]["evidence"])
        d["HTTP 500 with an engine exception: D"] = rules("H::t") == ["D"]
        d["HTTP 500 alone: no D"] = rules("H2::t") == []
        t = out["suggest_t"]
        t["no clone: no T"] = rules("A::t") == ["D"] and rules("B::t") == [] and "suggested" not in man("A::t")
        cmd_classify(nr)
        t["every failure changes the file: T"] = rules("A::t") == ["T", "D"] and rules("B::t") == ["T"]
        t["a failure whose diff lacks the file: no T"] = rules("C::t") == []
        t["no PR base, no base_branch: no T"] = rules("P::t") == []
        t["no base_branch: the PR's base, a step that leaves the file alone: no T"] = rules("Q::t") == []
        st = man("A::t").get("suggested") or {}
        t["manual.json keeps rule, evidence (file, sha, merge-base), verified commits"] = (
            st.get("rule") == "T" and st.get("verified") == [c1]
            and all(x in st.get("evidence", "") for x in ("src/A.php", c1, f"merge-base {base}", "with main")))
        jdump(os.path.join(sd, "scan.json"), dict(scan_, base_branch="main"))
        cmd_classify(nr)
        t["scan.json base_branch stands in for a missing PR base"] = rules("P::t") == ["T"]
        t["base_branch before the PR's base: the project's change counts"] = rules("Q::t") == ["T"]
        cmd_classify(ns)
        t["kept without --repo"] = rules("A::t") == ["T", "D"] and rules("B::t") == ["T"] and rules("P::t") == ["T"]
        mj = jload(os.path.join(sd, "manual.json"))
        mj[sid("A::t", eng)]["suggested"]["evidence"] = "kept"
        jdump(os.path.join(sd, "manual.json"), mj)
        cmd_classify(nr)
        t["verified commits are not checked again"] = bl()[sid("A::t", eng)]["suggested"][0]["evidence"] == "kept"
        write(recs + [rec(6, 61, "A::t", "o:feat", c1b, eng, "main")])
        cmd_classify(ns)
        t["a new commit, no clone: T hidden, kept in manual.json"] = (
            rules("A::t") == ["D"] and (man("A::t").get("suggested") or {}).get("evidence") == "kept")
        cmd_classify(nr)
        st = man("A::t").get("suggested") or {}
        t["a new commit with a clone: checked again"] = (rules("A::t") == ["T", "D"] and st.get("verified") == sorted([c1, c1b])
                                                         and st.get("evidence") != "kept")
        recs += [rec(6, 61, "A::t", "o:feat", c1b, eng, "main"), rec(8, 81, "P::t", "feature/p", c4, eq)]
        write(recs)
        cmd_classify(nr)
        t["a new commit that lacks the file: T and its manual.json record gone"] = (
            rules("P::t") == [] and "suggested" not in man("P::t"))

        # a merged branch, and a PR against another maintained branch than base_branch
        def merge(into, what):
            git_("checkout", "-q", into)
            git_("merge", "-q", "--no-ff", "-m", f"merge {what}", what)
            return git_("rev-parse", "HEAD")[:10]

        def t_of(key, sha, base_, base_branch=""):
            return suggest_t({"key": key, "occurrences": [{"sha": sha, "base": base_}]}, Git(repo), base_branch,
                             re.compile(r"^(main|1\.x)$")) or {}
        m1 = merge("main", c1b)
        commit("main", None, {"src/later.php": "l"})
        x1 = commit("1.x", base, {"src/A.php": "from 1.x"})
        x2 = commit("fix1x", x1, {"src/B.php": "fix"})
        ev = t_of("A::t", c1, "main").get("evidence", "")
        t["a merged branch: compared with the base before its merge"] = f"merge-base {base} with main before its merge {m1}" in ev
        t["a merged branch that leaves the file alone: no T"] = t_of("C::t", c1, "main") == {}
        git_("checkout", "-q", "main")
        direct = commit("main", None, {"src/A.php": "pushed"})
        commit("main", None, {"src/later.php": "l2"})
        t["a commit pushed to the base itself: no T"] = t_of("A::t", direct, "main") == {}
        t["a PR against a maintained branch: that branch, not base_branch"] = (
            "with 1.x" in t_of("B::t", x2, "1.x", "main").get("evidence", "") and t_of("A::t", x2, "1.x", "main") == {})
        merge("1.x", x2)
        t["the same once merged"] = "with 1.x before its merge" in t_of("B::t", x2, "1.x", "main").get("evidence", "")

        f_ = out["suggest_fields"]
        cmd_candidates(argparse.Namespace(dir=sd, repo=None, kb=None))
        cands = jload(os.path.join(sd, "out", "candidates", "candidates.json"))
        ra = next(r for r in cands if r["test"] == "A::t")
        f_["candidates.json: suggested, T then D"] = [s["rule"] for s in ra.get("suggested") or []] == ["T", "D"]
        f_["candidates.json: no field without a suggestion"] = "suggested" not in next(r for r in cands if r["test"] == "C::t")
        text = open(os.path.join(sd, "out", "candidates", ra["file"]), encoding="utf-8").read()
        f_["candidate file: a suggested verdict line per rule, with evidence and the confirm command"] = (
            "| suggested verdict | real, rule T: src/A.php changed" in text and "| suggested verdict | real, rule D: engine" in text
            and "--accept-suggested T --owner <you>" in text)
        f_["the entry stays in todo/unknown"] = ra["group"] == ["todo", "unknown"]

        def an(**kw):
            return argparse.Namespace(**{**dict(dir=sd, match=None, match_flag=None, status=None, owner=None,
                                                override=None, notes=None, append_notes=None, board=None, fixed_by=None,
                                                merged_at=None, fix_commit=None, all_sigs=False, cause=None,
                                                accept_suggested=None), **kw})
        a = out["accept_suggested"]
        before = jload(os.path.join(sd, "manual.json"))
        for k, ns_ in (("no --owner: refused", an(accept_suggested="T")),
                       ("with --status: refused", an(accept_suggested="T", owner="me", status="triaged"))):
            try:
                cmd_annotate(ns_)
                a[k] = False
            except SystemExit:
                a[k] = jload(os.path.join(sd, "manual.json")) == before
        err.seek(0)
        err.truncate(0)
        hits = cmd_annotate(an(accept_suggested="T", owner="me", match_flag="^B::"))
        a["--match narrows, count printed"] = hits == [sid("B::t", eq)] and "accept-suggested T: 1 entries" in err.getvalue()
        mb_ = man("B::t")
        a["status not-flaky, override real, owner"] = (mb_.get("status"), mb_.get("classification_override"),
                                                       mb_.get("owner")) == ("not-flaky", "real", "me")
        a["dated note naming rule, confirmer and evidence"] = bool(re.fullmatch(
            r"\d{4}-\d\d-\d\d: rule T suggested, confirmed by me: src/B\.php changed by every failing commit .*",
            mb_.get("notes") or ""))
        after = jload(os.path.join(sd, "manual.json"))
        a["entries not accepted are untouched"] = {k: v for k, v in after.items() if not k.startswith("B::")} == {
            k: v for k, v in before.items() if not k.startswith("B::")}
        a["the accepted entry leaves the suggestions"] = rules("B::t") == [] and "suggested" not in mb_
        b = out["suggest_both"]
        b["an entry with T and D shows both"] = rules("A::t") == ["T", "D"]
        hits = cmd_annotate(an(accept_suggested="D", owner="me", match_flag="^A::"))
        ma = man("A::t")
        b["confirming D alone closes it, the note names D"] = (
            hits == [sid("A::t", eng)] and ma.get("status") == "not-flaky"
            and "rule D suggested, confirmed by me: engine error" in ma.get("notes", "") and "rule T" not in ma.get("notes", ""))
        b["it no longer counts for T"] = cmd_annotate(an(accept_suggested="T", owner="me", match_flag="^A::")) == []
        a["every open entry carrying D"] = sorted(cmd_annotate(an(accept_suggested="D", owner="me"))) == sorted(
            [sid("S1::t", eng), sid("X::t", "Widget registry mismatch"), sid("H::t", http500)])
    return out


# ---------------------------------------------------------------- trials
TRIAL = re.compile(r"\[T\] ([a-z0-9][a-z0-9-]*): ")
PORTS = re.compile(r"^Ports: ([a-z0-9][a-z0-9-]*) ([0-9a-f]{7,40})$", re.M)


def cmd_trials(args):
    print("\n".join(trials(os.path.dirname(os.path.abspath(__file__)), args.method)))


def trials(cwd, method):
    """Lines of `trials`: the method changes this analysis tries out before they go to the method (METHOD-PATHS header).
    A trial is a commit `[T] <piece>: ...`. The method commit that ports a piece says `Ports: <piece> <sha>`, the analysis
    commit it was made from: once merged here, that commit's trials of the piece are done, later ones are not. The files
    come from the diff with the last method commit merged, so a hunk the port left out shows up there."""
    def git(*a):
        r = claim_git(top, *a)
        if r.returncode:
            sys.exit(f"trials: git {a[0]} failed: {' '.join(r.stderr.split())}")
        return r.stdout.strip()

    def paths_of(rev):
        r = claim_git(top, "show", f"{rev}:METHOD-PATHS")
        return [ln.strip() for ln in r.stdout.splitlines() if ln.strip() and not ln.startswith("#")]
    top = cwd
    top = git("rev-parse", "--show-toplevel")
    if claim_git(top, "rev-parse", "-q", "--verify", f"{method}^{{commit}}").returncode:
        sys.exit(f"trials: no {method} here: add the remote of the method (METHOD-PATHS header) and fetch it")
    base = git("merge-base", method, "HEAD")
    ports = PORTS.findall(git("log", "--format=%B", base))
    paths = paths_of(base) + paths_of("HEAD")
    open_, touched, out = {}, set(), []
    for line in filter(None, git("log", "--no-merges", "--reverse", "--format=%H %s", f"{base}..HEAD").split("\n")):
        sha, subject = line.split(" ", 1)
        m = TRIAL.match(subject)
        if not m or any(piece == m[1] and claim_git(top, "merge-base", "--is-ancestor", sha, upto).returncode == 0
                        for piece, upto in ports):
            continue
        open_.setdefault(m[1], []).append(f"  {sha[:10]} {subject[m.end():]}")
        files = git("show", "--format=", "--name-only", sha).split("\n")
        touched.update(files)
        other = [f for f in files if f and not method_path_covers(paths, f)]
        if other:
            out.append(f"warning: {sha[:10]} also touches files the method does not own: {', '.join(other)}")
    for piece, commits in sorted(open_.items()):
        out += [f"{piece}: {len(commits)} trial commit{'s' * (len(commits) > 1)} not ported", *commits]
    differ = [f for f in git("diff", "--name-only", base, "HEAD").split("\n") if f and method_path_covers(paths, f)]
    out.append(f"method files that differ from the method merged here ({base[:10]}): {', '.join(differ) or 'none'}")
    left = [f for f in differ if f not in touched]
    if left:
        out.append(f"warning: no unported trial touches {', '.join(left)}: a hunk a port left out, or an edit without [T]")
    behind = int(git("rev-list", "--count", f"HEAD..{method}"))
    if behind:
        out.append(f"{method} has {behind} commit{'s' * (behind > 1)} not merged here")
    return out


# ---------------------------------------------------------------- main
def load_repo_config(args):
    """scan.json "repo" and "parser" of this state directory; absent = symfony/symfony."""
    global REPO
    scan = jload(p(args, "scan.json"), {}) or {}
    REPO = scan.get("repo", DEFAULT_REPO)
    gitlab = scan.get("gitlab") or {}
    if gitlab and (not re.fullmatch(r"[\w-]+(\.[\w-]+)+", str(gitlab.get("host"))) or set(gitlab) - {"host", "forks", "delay"}
                   or "repo" not in scan):
        raise SystemExit(f"{p(args, 'scan.json')}: gitlab must be {{\"host\": \"<host name>\"}} (options: forks, delay), with "
                         "`repo` the project's path")
    GITLAB.clear()
    GITLAB.update(gitlab)
    apply_parser_config(scan.get("parser") or {})
    if scan.get("maintained_branches") and not CFG.get("maintained_branches_regex"):
        # here, never later: CFG is part of the parse cache's key, so a value set after a parse makes the next one read every log
        CFG["maintained_branches_regex"] = "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$"


def apply_parser_config(block):
    """Set CFG and rebuild the rule lists from their defaults (safe to call several times in one process)."""
    global INFRA
    SIG_RULES[:] = [(re.compile(rx), to) for rx, to in block.get("sig_rules") or []] + list(DEFAULT_SIG_RULES)
    unknown = sorted(set(block) - set(PARSER_OPTIONS) - set(PARSERS))
    unknown += sorted(f"{n}.{k}" for n in PARSERS if isinstance(block.get(n), dict)
                      for k in block[n] if k not in PARSERS[n][1])
    unknown += sorted(f"parsers: {n}" for n in block.get("parsers") or [] if n not in PARSERS)
    if unknown:
        raise SystemExit(f"scan.json parser: unknown option(s) {', '.join(unknown)}")
    CFG.clear()
    CFG.update(block)
    extra_infra = parser_opts("infra").get("infra", [])  # flat list, or the "infra": {"infra": [...]} sub-block
    INFRA_KEYS[:] = list(DEFAULT_INFRA_KEYS) + [tuple(x) for x in extra_infra]
    INFRA = re.compile("|".join(f"(?:{p_})" for p_, _ in INFRA_KEYS))
    REAL_PATTERNS[:] = list(DEFAULT_REAL_PATTERNS) + [tuple(x) for x in CFG.get("real_patterns", [])]
    drop = set(CFG.get("drop_flaky_patterns", []))
    if drop - {label for _, label in DEFAULT_FLAKY_PATTERNS}:
        raise SystemExit(f"scan.json parser: drop_flaky_patterns: unknown label(s) {sorted(drop - {l for _, l in DEFAULT_FLAKY_PATTERNS})}")
    FLAKY_PATTERNS[:] = [x for x in DEFAULT_FLAKY_PATTERNS if x[1] not in drop] + [tuple(x) for x in CFG.get("flaky_patterns", [])]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", help="state directory holding scan.json (e.g. flaky-scan/symfony); required except for selftest")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="fetch failed runs/jobs/logs with gh")
    c.add_argument("--since", required=True, help="YYYY-MM-DD (inclusive)")
    c.add_argument("--until", required=True, help="YYYY-MM-DD (inclusive)")
    c.add_argument("--workflows", nargs="+", help=f"default: scan.json workflows, else {' '.join(WORKFLOWS)}")
    c.add_argument("--events", nargs="+", help="default: scan.json events, else push")
    c.add_argument("--branches", nargs="*", default=[], help="only these branches (default: all)")
    c.add_argument("--refresh", action="store_true", help="re-download logs already cached")
    c.add_argument("--jobs", "--parallel", dest="jobs", type=int, default=4,
                   help="gh calls at a time (job lists and logs; default 4)")
    c.add_argument("--force", action="store_true", help="also re-process runs already in runs.jsonl")
    c.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    c.add_argument("--all-runs", action="store_true",
                   help="list every completed run, green ones included (no logs) -> allruns.jsonl")
    c.add_argument("--reruns", action="store_true",
                   help="runs green after a re-run: fetch the failed jobs of their earlier attempts")
    ex = sub.add_parser("extract", help="cache/logs -> <dir>/extracts/<job>.txt, committable (the failure output of "
                                        "each job and its surroundings)")
    ex.add_argument("--refresh", action="store_true", help="rewrite the extracts already there")

    i = sub.add_parser("ingest-mcp", help="load GitHub MCP JSON dumps into the cache")
    i.add_argument("files", nargs="+", help="files or globs")
    i.add_argument("--run-id", type=int, help="run id for single-job dumps")
    i.add_argument("--force", action="store_true", help="also re-ingest runs already in runs.jsonl")

    pa = sub.add_parser("parse")
    pa.add_argument("--repo", help="clone of the repository: completes test names cut by `artisan test`")
    pa.add_argument("--strict", action="store_true",
                    help="keep no record or runs.jsonl job id of a job whose full log is in the cache: applies a rule "
                         "that was removed or narrowed (what `rebuild-check --from-cache` reports)")
    pa.add_argument("--full", action="store_true", help="re-read every cached log (ignore the parse cache, cache/parse/)")
    cl = sub.add_parser("classify")
    cl.add_argument("--repo", help="upstream clone for fix checks (git merge-base --is-ancestor)")
    l = sub.add_parser("link", help="attach related issues/PRs via the search API")
    l.add_argument("--classes", nargs="+", default=list(LINK_CLASSES),
                   help="classes whose entries are searched (default: %(default)s)")
    l.add_argument("--refresh", action="store_true", help="also entries already searched (links or links_searched); "
                   "each term is searched again, not read from the search cache")
    l.add_argument("--quick", action="store_true", help="search only the method name")
    l.add_argument("--match", help="only entries whose key matches this regex")
    l.add_argument("--sleep", type=float, help=f"minimum seconds between two searches (default {SEARCH_FLOOR}; the "
                   "pace otherwise follows the x-ratelimit headers of the search API)")
    l.add_argument("--all-entries", action="store_true",
                   help="also entries that get no candidate file (scan.json candidate_min_branches)")
    l.add_argument("--dry-run", action="store_true", help="count the entries and search calls, search nothing")
    sub.add_parser("report")
    rs = sub.add_parser("resolve", help="find the failing test of UNATTRIBUTED jobs (annotations / full log)")
    rs.add_argument("--log-urls", help="JSON {job_id: logs_url} e.g. from MCP get_job_logs return_content=false")
    rs.add_argument("--jobs", nargs="*", type=int, help="extra job ids to resolve")
    rs.add_argument("--no-gh", action="store_true", help="do not call gh (annotations / logs endpoints)")
    rs.add_argument("--refetch", action="store_true",
                    help="download full logs and annotations again even when cache/ holds them (job meta \"full\": true, "
                         "cache/annotations/)")
    rs.add_argument("--parallel", type=int, default=4,
                    help="jobs resolved at a time (annotations and full logs; default 4; --jobs lists job ids)")
    rs.add_argument("--full-logs", action="store_true",
                    help="also fetch the full log when the tail or annotations named the failure: `all` can only "
                         "attribute a job to a test from a log in cache/")
    rs.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    a = sub.add_parser("annotate", help="set manual fields on one backlog entry")
    a.add_argument("match", nargs="?", help="regex selecting exactly one key")
    a.add_argument("--match", dest="match_flag", metavar="REGEX", help="the same regex, as an option")
    a.add_argument("--accept-suggested", choices=SUGGEST_RULES,
                   help="confirm a suggested verdict: every open entry carrying it (--match narrows them) takes status "
                        "not-flaky and a dated note; needs --owner")
    a.add_argument("--status", choices=STATUSES)
    a.add_argument("--owner")
    a.add_argument("--override", choices=["", "flaky", "real", "unknown", "infra", "state-leak"],
                   help="state-leak: a test fails from state another test or a helper left behind (set by a triage only)")
    a.add_argument("--notes", help="replace the notes")
    a.add_argument("--append-notes", help="add a line '<UTC date>: <text>' to the notes")
    a.add_argument("--board", help="board record, e.g. fix-12")
    a.add_argument("--fixed-by", help="upstream PR number that fixed it; '' removes the fix record (PR, merge "
                                      "date, commits); the status is left as it is")
    a.add_argument("--merged-at", help="merge date of that PR (ISO 8601)")
    a.add_argument("--fix-commit", action="append", metavar="BRANCH=SHA",
                   help="merge commit of the fix on a branch (repeatable)")
    a.add_argument("--cleared", metavar="BRANCH=DAY", help="failures on this branch, which the fix does not reach or which came "
                                                           "after it, are something else up to that day; needs --why; 'BRANCH=' removes it")
    a.add_argument("--why", help="with --cleared: what failed there, in one line")
    a.add_argument("--all-sigs", action="store_true", help="apply to every entry the regex matches")
    a.add_argument("--cause", help="cause slug of causes.json (a flaky or state-leak verdict, or a triaged CI entry); "
                                   "'' removes it")
    ca = sub.add_parser("cause", help="create or edit a cause of causes.json (the cards of the Candidates site)")
    ca.add_argument("slug", help="lowercase letters, digits, hyphens; 40 characters at most")
    ca.add_argument("--title")
    ca.add_argument("--mechanism", help="one line: why the tests fail")
    ca.add_argument("--confidence", choices=[*CONFIDENCE, ""], help="how the mechanism is known: read in the code, likely (inferred), or a "
                                                                    "guess; a new mechanism without it has none; '' clears it")
    ca.add_argument("--evidence", action="append", help="one evidence line (repeatable; replaces the list)")
    ca.add_argument("--fix-idea")
    ca.add_argument("--board", help="board record of the fix, e.g. fix-12 or ux-03 (set at Pick); '' removes it")
    ca.add_argument("--lead", help="the branch that stays red whose cause this is, its id in `alerts`: <workflow>@<branch>@<run>; '' removes it")
    ca.add_argument("--ticket", help="the ticket that meets the analysis's pre-fix gate (KNOWLEDGE.md \"This analysis\"); "
                                     "'' removes it")
    ca.add_argument("--actionable", choices=["yes", "no", ""],
                    help="verdict of a CI card: will the team fix the environment? Needs --by and --why; '' clears it")
    ca.add_argument("--by", help="who gave the --actionable verdict")
    ca.add_argument("--why", help="why, in one line")
    cm = sub.add_parser("claim", help="at Pick: set the board record of a cause or entry, commit it and push it to origin's "
                                      f"main; exit code {CLAIM_TAKEN} when another record holds it")
    cm.add_argument("what", help="cause slug, or entry: its id `key#sig` or a regex with a `#` that selects one")
    cm.add_argument("--board", required=True, help="the board record you reserved, e.g. fix-12")
    co = sub.add_parser("close", help="after the merge: mark a fix's entries fixed on origin's main, in every state directory "
                                      "(no --dir), with its fix-log row; --list names the records not closed")
    co.add_argument("ids", nargs="+", metavar="id", help="board record, e.g. fix-12 (several: no option but --with)")
    co.add_argument("--list", action="store_true", help="these records are final: print those not closed, and why; writes nothing")
    co.add_argument("--with", dest="others", nargs="+", metavar="ID", help="the fix's other records, one per pull request, when "
                                                                           "the repository does not name them yet")
    co.add_argument("--also", metavar="REGEX", help="also these entries of the record or of the fix's other records, whatever "
                                                    "their status; refused when one failed after the merge day")
    co.add_argument("--pr", metavar="OWNER/REPO#N", help="the merged pull request (default: pull-requests.json)")
    co.add_argument("--fixed-by", type=int, metavar="N", help="with --merged-at and --fix-commit, for a merge gh cannot read: "
                                                              "the pull request's number, on a GitLab the issue's")
    co.add_argument("--merged-at", help="merge date (ISO 8601)")
    co.add_argument("--fix-commit", action="append", metavar="BRANCH=SHA", help="merge commit on a branch (repeatable)")
    co.add_argument("--log-file", metavar="PATH", help="the fix log, from the repository's root (KNOWLEDGE.md key Fix log)")
    co.add_argument("--log", metavar="ROW", help="its new table row, `| <id> | ...`; the whole text of a file that does not exist")
    rl = sub.add_parser("release", help="a fix ended with nothing merged: take its board record off its causes and open entries on "
                                        "origin's main, so that another fixer can claim them (no --dir)")
    rl.add_argument("id", help="board record, e.g. fix-12")
    rl.add_argument("--why", required=True, help="one line for the next fixer: what was tried, why it ended")
    rl.add_argument("--branch", help="the fix branch kept, e.g. owner:fix-foo")
    rl.add_argument("--log-file", metavar="PATH", help="as for `close`")
    rl.add_argument("--log", metavar="ROW", help="as for `close`")
    fs = sub.add_parser("fix-states", help="write fix-states.json, the coarse state of every board record, on origin's main (no --dir)")
    fs.add_argument("records", help="saved answer of a query of all the board's records, or a JSON object {id: stage}")
    ho = sub.add_parser("holds", help="copy the board's repositories on hold into scan.json, on origin's main (no --dir)")
    ho.add_argument("repos", help="saved answer of a query of all the board's repository documents (data/flaky/repos)")
    se = sub.add_parser("seen", help="run already classified? / error already seen? / already fixed?")
    se.add_argument("--run", type=int)
    se.add_argument("--job", type=int)
    se.add_argument("--excerpt", help="first error line; matched by signature")
    se.add_argument("--key", help="regex on the test key")
    se.add_argument("--occurrences", type=int, default=0, metavar="N",
                    help="also print the N latest occurrences of each hit: date, branch, sha, run, job")
    bf = sub.add_parser("backfill", help="the commit of each recorded pull request that has none (git log in an upstream clone)")
    bf.add_argument("--repo", required=True)
    bf.add_argument("--remote", default="origin")
    bf.add_argument("--branches", nargs="*", default=[], help="extra branches to search")
    bf.add_argument("--from-notes", action="store_true", help="also entries with no recorded fix whose notes say 'fixed by #NNNN'")
    bf.add_argument("--refresh", action="store_true")
    uc = sub.add_parser("upstream-changes", help="open causes whose test method changed on a maintained branch, in a commit no failure ran with")
    uc.add_argument("--repo", required=True, help="an upstream clone, fetched")
    uc.add_argument("--remote", default="upstream")
    al = sub.add_parser("alerts", help="mass failures that may be flaky, and maintained branches that stay red: list the open ones, or close one")
    al.add_argument("--all", action="store_true", help="the closed and the ruled ones too")
    al.add_argument("--close", metavar="SIG", help="close the alert of this signature (a red branch: the lead's id), with --why and --by")
    al.add_argument("--final", action="store_true", help=f"with --close, a red branch: for good, not for {RED_AGAIN_DAYS} days (a workflow removed or renamed)")
    al.add_argument("--why", help="what it was, and how it is known")
    al.add_argument("--by", help="who closes it, e.g. scan-triage")
    pp = sub.add_parser("pipe", help="print what waits for a triage in --dir as JSON")
    pp.add_argument("--all", action="store_true", help="no --dir: one JSON line per repository, the `pipe` field of its board document")
    pp.add_argument("--held", action="store_true", help="with --all: count the repositories on hold too")
    cd = sub.add_parser("candidates", help="write candidates/*.md, candidates.json, others.json and groups.json")
    cd.add_argument("--kb", help="path to KNOWLEDGE.md (default: KNOWLEDGE.md next to flaky-scan/); targets/ and repro/ are read next to it")
    sr = sub.add_parser("scan-report", help="the totals of a SCAN-<date>.md against a commit, each with a second count")
    sr.add_argument("--base", default="HEAD", help="commit to compare with (default HEAD: before committing the scan)")
    sr.add_argument("--since", help="start of the runs API counts: failed runs by day, report_workflows (default scan.json since)")
    sr.add_argument("--no-gh", action="store_true", help="skip the runs API counts (gh calls)")
    rc = sub.add_parser("rebuild-check", help="rebuild backlog.json from the inputs alone in a temp dir; print differing ids")
    rc.add_argument("--from-cache", action="store_true",
                    help="also re-parse the cached job logs: print the failures.jsonl records and runs.jsonl rows "
                         "that today's parser no longer gives, or gives anew (run it after a parser or rule change)")
    st = sub.add_parser("selftest", help="parse selftest/*.log and compare with the expected records")
    st.add_argument("--update", action="store_true", help="rewrite selftest/*.expected.json")
    pg = sub.add_parser("pages", help="build the Candidates site (board/pages/ and its data) from the committed scans (no --dir)")
    pg.add_argument("--out", required=True, help="output directory, e.g. _site")
    tr = sub.add_parser("trials", help="method changes tried in this analysis and not ported to the method yet (no --dir)")
    tr.add_argument("--method", default="method/main", help="the method's branch, fetched before (default method/main)")
    sc = sub.add_parser("scan", help="the scan recipe: collect, parse, resolve --full-logs, classify, link --quick, report, candidates")
    sc.add_argument("--until", required=True, help="YYYY-MM-DD (inclusive), the new end of the window")
    sc.add_argument("--since", help="YYYY-MM-DD: start of a first scan (default: scan.json until)")
    sc.add_argument("--overlap", type=int, default=14,
                    help="days before the previous until that --all-runs and --reruns list again (default 14: a re-run "
                         "keeps its run's creation date; the longest delay measured was 9.81 days)")
    sc.add_argument("--repo", help="clone of the repository, passed to every `all`")
    sc.add_argument("--kb", help="path to KNOWLEDGE.md")
    sc.add_argument("--jobs", type=int, default=8, help="gh calls at a time in collect and resolve (default 8)")
    sc.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    sc.add_argument("--extract", action="store_true", help="last: `extract` (writes <dir>/extracts/, to commit)")
    sc.add_argument("--archive-month", metavar="YYYY-MM",
                    help="last: archive the cached logs of the runs created that month into one .tar.xz (--archive-dir)")
    sc.add_argument("--archive-dir", help="directory of the archive, outside any git work tree")
    nx = sub.add_parser("next", help="the causes to fix next, spread over the stacks, as JSON; or the fixer's prompt of one (no --dir)")
    nx.add_argument("--parallel", type=int, default=3, help="how many fixers (default 3)")
    nx.add_argument("--repo", nargs="+", help="only these: owner/repo, repo or stack")
    nx.add_argument("--no-gh", action="store_true", help="do not search for open pull requests on the picks")
    nx.add_argument("--prompt", metavar="DIR/CAUSE", help="print the start prompt of that cause, claimed or not")
    nx.add_argument("--board", help="with --prompt: the board record that already claims it")
    ni = sub.add_parser("nightly", help="scan every state directory (not those on hold, nor of scan.json \"nightly\": false), one commit (no --dir)")
    ni.add_argument("--until", required=True, help="YYYY-MM-DD (inclusive): yesterday, since today's runs are not over")
    ni.add_argument("--overlap", type=int, default=3, help="as `scan` (default 3; 14 once a week, for the late re-runs)")
    ni.add_argument("--parallel", type=int, default=8, help="repositories at a time (default 8: they wait for GitHub most of the time)")
    ni.add_argument("--minutes", type=int, default=300, help="start no scan after that long (default 300)")
    ni.add_argument("--dirs", nargs="+", metavar="NAME", help="only these state directories")
    ni.add_argument("--push", action="store_true", help="commit the scans and push them to origin's main")
    sa = sub.add_parser("scan-all", help="scan and scan-report every state directory not on hold, several at a time; commits nothing (no --dir)")
    sa.add_argument("--out", required=True, help="directory of the logs and reports, outside the checkout; the same one again takes up a cut run")
    sa.add_argument("--parallel", type=int, default=4, help=f"repositories at a time (default 4, {SCAN_ALL_MAX} at most)")
    sa.add_argument("--until", help="YYYY-MM-DD (inclusive), default today, UTC")
    sa.add_argument("--dirs", nargs="+", metavar="NAME", help="only these state directories, on hold or not")
    al = sub.add_parser("all", help="parse + classify + report + candidates")
    al.add_argument("--repo", help="upstream clone for fix checks and for cut test names")
    al.add_argument("--kb", help="path to KNOWLEDGE.md")
    al.add_argument("--full", action="store_true", help="parse: re-read every cached log (ignore cache/parse/)")

    for x in (ap, *sub.choices.values()):  # before or after the command
        x.add_argument("--quiet", action="store_true", default=False if x is ap else argparse.SUPPRESS,
                       help=f"no progress lines (stderr, every {PROGRESS_EVERY} s once a command has run that long); "
                            "results, warnings and rate-limit waits stay")

    args = ap.parse_args()
    if not args.quiet:
        progress_heartbeat()
    if args.cmd in ("scan-report", "rebuild-check"):
        RunStep(args.cmd).__enter__()  # to the end of the process
    if args.cmd == "selftest":
        return cmd_selftest(args)
    if args.cmd == "pages":
        return cmd_pages(args)
    if args.cmd == "pipe" and args.all:
        return cmd_pipe(args)
    if args.cmd == "close":
        return cmd_close(args)
    if args.cmd == "release":
        return cmd_release(args)
    if args.cmd == "fix-states":
        return cmd_fix_states(args)
    if args.cmd == "holds":
        return cmd_holds(args)
    if args.cmd == "trials":
        return cmd_trials(args)
    if args.cmd == "next":
        return cmd_next(args)
    if args.cmd == "nightly":
        sys.exit(cmd_nightly(args))
    if args.cmd == "scan-all":
        sys.exit(cmd_scan_all(args))
    if not args.dir or not os.path.isfile(p(args, "scan.json")):
        ap.error(f"--dir must name a state directory that holds scan.json (got {args.dir!r}); "
                 f"e.g. --dir flaky-scan/symfony. A new repository: create <dir>/scan.json with its \"repo\" first.")
    legacy = [n for n in LEGACY_DERIVED if os.path.exists(p(args, n))]
    if legacy:
        sys.exit(f"{args.dir}: legacy derived files {', '.join(legacy)} (now in out/, git-ignored). Fix: "
                 f"git rm -r --cached --ignore-unmatch {' '.join(p(args, n) for n in legacy)} && rm -r "
                 f"{' '.join(p(args, n) for n in legacy)}; manual fields live in manual.json: if you edited them in "
                 f"backlog.json, re-run `annotate`.")
    load_repo_config(args)
    if getattr(args, "skip_branches", "unset") is None:
        args.skip_branches = (jload(p(args, "scan.json"), {}) or {}).get("out_of_scope_branches", [])
    if args.cmd == "collect":
        scan = jload(p(args, "scan.json"), {}) or {}
        args.workflows = args.workflows or scan.get("workflows") or ([] if on_gitlab() else WORKFLOWS)
        args.events = args.events or scan.get("events") or (GITLAB_EVENTS if on_gitlab() else ["push"])
        scan.update({"since": min(filter(None, [scan.get("since"), args.since])),
                     "until": max(filter(None, [scan.get("until"), args.until])), "scanned_at": utc_now(),
                     **({} if on_gitlab() else {"workflows": sorted(set(scan.get("workflows", [])) | set(args.workflows))}),
                     "events": sorted(set(scan.get("events", [])) | set(args.events))})
        jdump(p(args, "scan.json"), scan)
    {"collect": cmd_collect, "ingest-mcp": cmd_ingest_mcp, "parse": cmd_parse, "classify": cmd_classify,
     "link": cmd_link, "report": cmd_report, "annotate": cmd_annotate, "resolve": cmd_resolve, "seen": cmd_seen,
     "backfill": cmd_backfill, "upstream-changes": cmd_upstream_changes, "candidates": cmd_candidates, "pipe": cmd_pipe, "selftest": cmd_selftest, "all": cmd_all,
     "rebuild-check": cmd_rebuild_check, "cause": cmd_cause, "alerts": cmd_alerts, "claim": cmd_claim,
     "extract": cmd_extract, "scan": cmd_scan, "scan-report": cmd_scan_report}[args.cmd](args)


if __name__ == "__main__":
    main()
