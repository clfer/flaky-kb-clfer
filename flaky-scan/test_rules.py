"""Tests of the rules kept as code: board/record.py, refresh.py, page_check.py, .claude/hooks/guard.py, commits.py, check_text.py.
`flaky_scan.py selftest` runs them (group "rules"); alone: python3 -m unittest flaky-scan/test_rules.py"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
sys.path[:0] = [HERE, os.path.join(TOP, "board")]
import check_text  # noqa: E402
import commits  # noqa: E402
import page_check  # noqa: E402
import record  # noqa: E402
import refresh  # noqa: E402

_spec = importlib.util.spec_from_file_location("guard", os.path.join(TOP, ".claude", "hooks", "guard.py"))
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

CLOCK, RED, GREEN = "2026-12-30T12:00:00Z", {"success": 3, "failure": 1, "pending": 0}, {"success": 4, "failure": 0, "pending": 0}
PENDING = {"success": 1, "failure": 0, "pending": 2}


def op(do="update", i="fix-12", **data):
    return {"op": do, "path": f"data/flaky/fixes/{i}", "ifVersion": "v", "data": data}


class Record(unittest.TestCase):
    def bad(self, o):
        return " ".join(record.problems(o, CLOCK))

    def test_good_writes_pass(self):
        for o in (op(stage="green", summary="Ready.", updated_at=CLOCK, review_url="u", review_title="t", review_read="owner"),
                  op(pr_url="https://github.com/o/r/pull/1", draft_link=record.DELETE), op(next=record.DELETE),
                  op(updated_at="2026-12-30T11:55:00Z"), {"op": "update", "path": "data/flaky/repos/x", "data": {"stage": "no"}}):
            self.assertEqual("", self.bad(o))

    def test_each_rule_refuses(self):
        for want, o in {"`stage`": op(stage="ready"), "`kind`": op(**{"kind": "flake"}),
                        "21 words": op(summary="w " * 21), "clock": op(updated_at="2026-12-30T12:02:00Z"),
                        "the form is": op(updated_at="2026-12-30T12:00:00+01:00"), "draft_link": op(pr_url="https://x"),
                        "issue_link": op(issue_url="u", issue_link="v"), "review_read": op(review_url="u", review_title="t"),
                        "owner: private": op(review_read="private"), "one branch": op(fix_branch="a b"), "no board id": op(i="Fix12", next="x")}.items():
            self.assertIn(want, self.bad(o))
        self.assertIn("clock", self.bad(op(updated_at="2026-12-30T11:40:00Z")))

    def test_a_new_record_needs_its_fields(self):
        o = op("set", num=12)
        del o["ifVersion"]
        self.assertIn("needs `kind`", self.bad(o))

    def test_stages_are_the_scanners(self):
        import flaky_scan
        self.assertEqual(set(flaky_scan.STAGE_STATES), set(record.STAGES))


class Decide(unittest.TestCase):
    """The table of the former step 4 of /flaky-kb-board-refresh, a row each."""
    def go(self, stage="waiting-for-review", verdict=None, rules=None, rec=None, **line):
        line = {"state": "open", "draft": False, "checks": GREEN, "new": [], "source": "api", **line}
        return refresh.decide({"stage": stage, "repo": "o/r", "summary": "s", **(rec or {})}, line, CLOCK, verdict, rules)

    def stage(self, *a, **k):
        w, ask, _ = self.go(*a, **k)
        self.assertIsNone(ask)
        return w.get("stage")

    def test_checks(self):
        self.assertEqual("ci-failed", self.stage(checks=RED))
        self.assertEqual("created", self.stage(checks=PENDING))
        self.assertEqual("waiting-for-review", self.stage("created"))
        self.assertIsNone(self.stage("commented"))
        self.assertIsNone(self.stage("ci-failed", checks="unknown"))
        self.assertEqual("created", self.stage("green", checks="none"))

    def test_ends(self):
        self.assertEqual("merged", self.stage(state="merged"))
        self.assertEqual("rejected", self.stage(state="closed"))

    def test_a_check_that_waits_for_a_maintainer_is_no_failure(self):
        rules = {"waiting_checks": ["multi-approvers"]}
        self.assertIsNone(self.stage(checks=RED, failed=["multi-approvers"], rules=rules))
        self.assertEqual("ci-failed", self.stage(checks={**RED, "failure": 2}, failed=["multi-approvers", "unit"], rules=rules))

    def test_our_request_waits_for_the_user_over_the_checks(self):
        for s in refresh.STICKY:
            self.assertIsNone(self.stage(s, checks=RED))
            self.assertIn("checks failed", self.go(s, checks=RED)[0]["summary"])

    def test_words_of_a_person_are_judged_not_guessed(self):
        said = [{"at": CLOCK, "user": "x", "kind": "comment", "text": "why?"}]
        w, ask, _ = self.go(new=said)
        self.assertEqual({}, w)
        self.assertEqual(["commented-action", "commented"], ask["choices"])
        self.assertEqual("commented", self.stage(new=said, verdict="commented"))
        self.assertIsNone(self.stage("requested-change", new=said, verdict="commented"))
        self.assertEqual("waiting-for-review", self.stage("commented-action", new=said, verdict="clear"))

    def test_formal_review_and_approval(self):
        ask = {"at": CLOCK, "user": "x", "kind": "review", "state": "CHANGES_REQUESTED", "text": "no"}
        self.assertEqual("requested-change", self.stage(new=[ask]))
        self.assertIn("Approved", self.go(new=[{**ask, "state": "APPROVED"}])[0]["summary"])

    def test_draft_by_a_maintainer_holds_until_ready(self):
        hold, ready = ({"at": CLOCK, "user": "m", "kind": "event", "event": e} for e in ("convert_to_draft", "ready_for_review"))
        self.assertEqual("maintainer-hold", self.stage(draft=True, new=[hold]))
        self.assertIsNone(self.stage("maintainer-hold", draft=True, checks=RED))
        self.assertEqual("waiting-for-review", self.stage("maintainer-hold", new=[ready]))

    def test_our_own_draft(self):
        w, _, lists = self.go("green", draft=True)
        self.assertEqual(({"draft": True}, [("author draft", "")]), (w, lists))
        w = self.go("green", draft=True, rules={"our_drafts": True})[0]
        self.assertEqual("created", w["stage"])
        self.assertIn("marks it ready", w["summary"])
        self.assertIs(False, self.go(rec={"draft": True})[0]["draft"])

    def test_no_pull_request_yet(self):
        self.assertIn("pushed_at", self.go("green", state="none", pushed=True)[0])
        self.assertEqual({}, self.go("green", state="none", pushed=True, rec={"pushed_at": CLOCK})[0])
        self.assertEqual("checks unknown", self.go("green", state="none", pushed="unknown")[2][0][0])
        self.assertEqual(({}, "checks unknown"), (self.go(state="unknown")[0], self.go(state="unknown")[2][0][0]))
        self.assertEqual(record.DELETE, self.go("green", new_pr_url="u")[0]["draft_link"])

    def test_unread_activity_changes_nothing(self):
        w, _, lists = self.go(checks=RED, new="unknown", activity_since=True, source="search")
        self.assertEqual(({}, "activity unread"), (w, lists[0][0]))

    def test_already_open_follows_their_state_alone(self):
        self.assertEqual("already-fixed", self.stage("already-open", state="merged"))
        self.assertEqual("dropped", self.stage("already-open", state="closed"))
        self.assertEqual("dropped", self.stage("already-open", draft=True))
        self.assertIsNone(self.stage("already-open", draft=True, rec={"other_pr_validated": True}))
        self.assertIsNone(self.stage("already-open", checks=RED))
        self.assertEqual("to decide", self.go("already-open", updated="2026-08-01T00:00:00Z")[2][0][0])

    def test_an_upstream_that_commits_itself_is_judged_from_the_issue(self):
        rules = {"by_issue": True}
        self.assertIn("merged", self.go(state="closed", rules=rules)[1]["choices"])
        self.assertEqual("merged", self.stage(state="closed", rules=rules, verdict="merged"))

    def test_plan_writes_what_the_board_accepts(self):
        recs = {f"fix-{n}": {"stage": "created", "repo": "o/r", "_version": n} for n in range(1, 61)}
        lines = [{"id": i, "state": "open", "draft": False, "checks": RED, "new": [], "pr": "o/r#1"} for i in recs]
        out = refresh.plan(recs, lines, refresh.now())
        self.assertEqual([50, 10], [len(c) for c in out["calls"]])
        self.assertEqual([], [p for c in out["calls"] for o in c for p in record.problems(o)])
        self.assertEqual([], refresh.plan(recs, lines, CLOCK, held=["o/r"])["calls"])
        quiet = refresh.plan({"fix-1": {**recs["fix-1"], "stage": "ci-failed"}}, lines[:1], CLOCK)
        self.assertEqual(([], 1), (quiet["calls"], quiet["unchanged"]))

    def test_every_summary_fits(self):
        self.assertEqual([], [s for s, t in refresh.SUMMARY.items() if len(t.split()) > record.SUMMARY_WORDS or s not in record.STAGES])

    def test_inputs(self):
        got = refresh.inputs({"a-1": {"stage": "already-open", "repo": "o/r", "other_pr_url": "t", "fix_branch": "b"},
                              "a-2": {"stage": "green", "repo": "o/r", "fix_branch": "b", "other_pr_url": "t"}, "a-3": {"stage": "merged"},
                              "a-4": {"stage": "green", "repo": "h/h"}}, ["h/h"], {"o/r": "me/r-fork"})
        self.assertEqual(["a-1", "a-2 theirs", "a-2"], [x["id"] for x in got])
        self.assertEqual(("t", None, "me/r-fork"), (got[0]["pr_url"], got[0].get("fix_branch"), got[2]["fork_repo"]))

    def test_repositories(self):
        docs = {"r": {"repo": "o/r", "status": "scan", "updated_at": "2026-11-01T00:00:00Z", "pipe": '{"pending": 1}', "_version": 3}}
        out = refresh.repos(docs, {}, [{"repo": "o/r", "pending": 2}, {"repo": "x/y", "pending": 1}, {"repo": "h/h", "on_hold": "d"}], CLOCK)
        self.assertEqual({"pending": 2}, out["calls"][0][0]["data"]["pipe"])
        self.assertEqual((["x/y"], ["o/r: 1 → 2"]), (out["no repo document"], out["pending updated"]))
        self.assertIn("no summary", out["stale repos"][0])

    def test_dates_say_nothing_was_left_open(self):
        none, at = {"repo": "o/r", "to_classify": 0, "candidates": 0, "alerts": 0, "again": 0}, "2026-11-20T09:00:00Z"
        old = {"triaged_on": "2026-11-10", "analysed_on": "2026-11-10T08:00:00Z"}
        def moved(document=old, **x):
            return refresh.cleared({**none, "scanned_at": at, **x}, document)
        self.assertEqual({"triaged_on": at, "analysed_on": at}, moved())
        self.assertEqual({"triaged_on": at, "analysed_on": at}, moved({}))
        self.assertEqual({"triaged_on": at}, moved(candidates=1))
        for count in ("to_classify", "alerts", "again"):
            self.assertEqual({}, moved(**{count: 1}))
            self.assertEqual({}, moved(**{count: None}))
        self.assertEqual({}, moved(scanned_at=""))
        self.assertEqual({"analysed_on": at}, moved({**old, "triaged_on": "2026-11-20T10:00:00Z"}))
        docs = {"r": {"repo": "o/r", "status": "scan", "_version": 3, **old}}
        out = refresh.repos(docs, {}, [{**none, "scanned_at": at}], CLOCK)
        self.assertEqual((at, at), tuple(out["calls"][0][0]["data"][k] for k in old))
        self.assertEqual(["o/r: triaged_on, analysed_on"], out["dates moved"])
        self.assertNotIn("again", out["calls"][0][0]["data"]["pipe"])

    def test_the_rules_file(self):
        refresh.load_rules(os.path.join(HERE, "pr-rules.json"))
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            f.write('{"o/r": {"our_draft": true}}')
            f.flush()
            self.assertRaises(SystemExit, refresh.load_rules, f.name)


class Guard(unittest.TestCase):
    def test_bash(self):
        for c in ("git push -f origin x", "cd a && git push --force origin x", "cat flaky-scan/pr/failures.jsonl", "cat a/out/BACKLOG.md"):
            self.assertTrue(guard.verdict("Bash", {"command": c}), c)
        for c in ("git push --force-with-lease origin x", "grep x flaky-scan/pr/failures.jsonl", "cat a/failures.jsonl | head -3",
                  "git commit -m 'never git push --force here'", "cat <<'E' > n\ngit push -f\nE", "git push origin main", "cat out/BACKLOG.md > /tmp/x"):
            self.assertEqual("", guard.verdict("Bash", {"command": c}), c)

    def test_read(self):
        self.assertTrue(guard.verdict("Read", {"file_path": "/k/flaky-scan/pr/failures.jsonl"}))
        self.assertEqual("", guard.verdict("Read", {"file_path": "/k/flaky-scan/pr/failures.jsonl", "limit": 20}))

    def test_the_hook_as_claude_code_runs_it(self):
        def run(text):
            return subprocess.run([sys.executable, os.path.join(TOP, ".claude/hooks/guard.py")], input=text, capture_output=True, text=True)
        r = run(json.dumps({"tool_name": "mcp__claude-artifacts__db_write", "tool_input": {"ops": json.dumps([op(stage="ready")])}}))
        self.assertEqual("deny", json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"])
        self.assertEqual((0, ""), (run("not json").returncode, run("not json").stdout))


class Commits(unittest.TestCase):
    def test_messages(self):
        for want, t in {"session line": "x\n\nClaude-Session: https://claude.ai/code/1", "reference": "[A] fixed by o/r#12",
                        "a mention": "[A] thanks @someone", "private": "[A] see claude.ai/artifact/1"}.items():
            self.assertIn(want if want != "session line" else "Claude-Session", " ".join(commits.message_problems(t)))
        for t in ("[A] fix-12 closed (#12)\n\nCo-Authored-By: Claude <noreply@anthropic.com>", "[A] a@b.fr, `@group`, @types/node, targets/ux"):
            self.assertEqual([], commits.message_problems(t))

    def test_scope(self):
        covers = lambda paths, f: f in paths  # noqa: E731
        for s, f, ok in (("[A] x", ["k"], 1), ("[A] x", ["m"], 0), ("[T] ab: x", ["m"], 1), ("[T] ab: x", ["m", "k"], 0), ("[T] x", ["m"], 0), ("x", ["k"], 0)):
            self.assertEqual(ok, not commits.scope_problems(s, f, ["m"], covers), s)

    def test_hooks_and_fix_branch_in_real_repositories(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
        with tempfile.TemporaryDirectory() as fx:
            kb, bare = os.path.join(fx, "kb"), os.path.join(fx, "bare")

            def run(*a, cwd=kb):
                return subprocess.run(a, cwd=cwd, env=env, capture_output=True, text=True)

            def git(*a):
                r = run("git", *a)
                self.assertEqual(0, r.returncode, r.stderr)
                return r.stdout.strip()

            def commit(name, message, *more):
                with open(os.path.join(kb, name), "a", encoding="utf-8") as f:
                    f.write("x\n")
                run("git", "add", name)
                return run("git", *more, "commit", "-m", message)
            run("git", "init", "-q", "--bare", "-b", "main", bare, cwd=fx)
            run("git", "init", "-q", "-b", "main", kb, cwd=fx)
            for f in (".githooks", "flaky-scan"):
                os.makedirs(os.path.join(kb, f))
            for f in ("commits.py", "flaky_scan.py", "gitlab_source.py"):
                shutil.copy(os.path.join(HERE, f), os.path.join(kb, "flaky-scan", f))
            for f in ("commit-msg", "pre-rebase", "pre-push"):
                shutil.copy(os.path.join(TOP, ".githooks", f), os.path.join(kb, ".githooks", f))
            for f, t in (("METHOD-PATHS", "flaky-scan/\nMETHOD-PATHS\nM.md\n"), ("KNOWLEDGE.md", "- **Commit identity**: `Ann <a@x.y>`.\n"), (".gitignore", "__pycache__/\n")):
                with open(os.path.join(kb, f), "w", encoding="utf-8") as h:
                    h.write(t)
            self.assertIn("hooksPath", run(sys.executable, "flaky-scan/commits.py", "install").stdout)
            self.assertEqual("nothing to change\n", run(sys.executable, "flaky-scan/commits.py", "install").stdout)
            self.assertEqual("DISABLED", git("remote", "get-url", "--push", "method"))
            git("add", ".")
            git("commit", "-q", "--no-verify", "-m", "start")
            git("remote", "add", "origin", bare)
            git("push", "-q", "-u", "origin", "main")
            self.assertEqual(0, commit("K.md", "[A] a fact").returncode)
            self.assertIn("method files", commit("M.md", "[A] a rule").stderr)
            self.assertEqual(0, commit("M.md", "[T] ab: a rule").returncode)
            self.assertIn("mention", commit("K.md", "[A] by @someone").stderr)
            git("reset", "-q", "--hard")
            self.assertEqual(0, run("git", "push", "-q", "origin", "main").returncode)
            self.assertIn("Rebase refused", run("git", "rebase", "--no-ff", "HEAD~1").stderr)
            commit("K.md", "[A] other", "-c", "user.name=Claude")
            self.assertIn("author Claude", run("git", "push", "-q", "origin", "main").stderr)
            git("reset", "-q", "--hard", "HEAD~2")
            commit("K.md", "[A] rewritten")
            self.assertIn("not a fast-forward", run("git", "push", "-q", "--force", "origin", "main").stderr)
            # a fix branch, checked from the analysis it belongs to
            tool = (sys.executable, os.path.join(kb, "flaky-scan/commits.py"), "fix-branch", kb)
            git("checkout", "-q", "-b", "fix-a")
            commit("K.md", "Fix it\n\nCo-Authored-By: Claude <n@x.y>", "-c", "core.hooksPath=/dev/null")
            self.assertEqual(0, run(*tool, "fix-a", "main").returncode)
            self.assertIn("AI tool", run(*tool, "fix-a", "main", "--no-trailer").stderr)
            commit("K.md", "Fix it", "-c", "core.hooksPath=/dev/null", "-c", "user.email=other@x.y")
            r = run(*tool, "fix-a", "main").stderr
            self.assertTrue("other@x.y" in r and "Co-Authored-By" in r, r)


class Page(unittest.TestCase):
    DRAFT = ("<style>header{--ctl:#000;--ctl-on:#fff}body{color:light-dark(#000,#fff)}html[lang=en] .fr,html[lang=fr] .en{display:none}</style>"
             "<header><!--icon--><!--controls--></header><p class=en>One</p><p class=fr>Un</p>")

    def test_built_page_passes(self):
        page = page_check.build(self.DRAFT, "o/r")
        self.assertEqual([], page_check.problems(page))
        self.assertIn("github.com/o/r", page)
        self.assertNotIn("github.com/o/r", page_check.build(self.DRAFT, "o/r", private=True))

    def test_each_fault_is_named(self):
        page = page_check.build(self.DRAFT, "o/r")
        for want, bad in {"controls": page.replace("localStorage", "x"), "drawing": page.replace("<g", "<i"), "in French": page + "<p class=en>x</p>",
                          "loads": page + "<script src='https://x.y/z.js'></script>", "local path": page + "/home/me/x",
                          "private text": page + "claude.ai/x", "warning": page + "w " * 801, "light-dark": page.replace("light-dark(#000,#fff)", "red")}.items():
            self.assertTrue(any(want in p for p in page_check.problems(bad)), want)
        self.assertRaises(SystemExit, page_check.build, "<p>", "o/r")


class Text(unittest.TestCase):
    def test_this_repository(self):
        self.assertEqual([], check_text.problems())

    def test_every_role_has_a_budget(self):
        self.assertEqual(set(check_text.ROLES), set(check_text.BUDGET))

    def test_a_broken_reference_is_found(self):
        files = {f: f for f in ("METHOD-PATHS", "PROTOCOL.md", "FIXER.md", "flaky-scan/flaky_scan.py")}
        with tempfile.TemporaryDirectory() as fx:
            os.makedirs(os.path.join(fx, "flaky-scan"))
            for name, text in {"METHOD-PATHS": "PROTOCOL.md\nFIXER.md\n", "FIXER.md": "## 2. Workflow\n- **Gate:** x\n",
                               "flaky-scan/flaky_scan.py": 'add_parser("claim") "--board"', "KNOWLEDGE.md": "- **Board:** x\n",
                               "PROTOCOL.md": '`FIXER.md`, "Gate"; `FIXER.md`, "Gone"; `board/gone.py`; `FIXER.md` section 9; `python3 flaky_scan.py clame x --bord y`; '
                                              '`KNOWLEDGE.md` keys **Board**, **Lost**'}.items():
                with open(os.path.join(fx, name), "w", encoding="utf-8") as f:
                    f.write(text)
            names = set(files) | {"KNOWLEDGE.md"}
            method = {"PROTOCOL.md", "FIXER.md"}
            got = " ".join(check_text.cited(fx, names, method) + check_text.commands(fx, method) + check_text.keys(fx, method))
            for want in ('"Gone"', "board/gone.py", "section 9", "no such command", "--bord", "**Lost**"):
                self.assertIn(want, got)
            for fine in ('"Gate"', "**Board**"):
                self.assertNotIn(fine, got)


def results():
    """{test: passed}, for flaky_scan.py selftest."""
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    names = [t.id().split(".", 1)[-1] for group in suite for t in group]
    run = unittest.TestResult()
    suite.run(run)
    for t, trace in run.failures + run.errors:
        print(f"{t.id()}\n{trace}", file=sys.stderr)
    failed = {t.id().split(".", 1)[-1] for t, _ in run.failures + run.errors}
    return {n: n not in failed for n in names}


if __name__ == "__main__":
    unittest.main()
