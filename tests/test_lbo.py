"""Tests for scripts/lbo.py. Each test builds a throwaway git repository."""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

LBO = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "lbo.py"
WINDOWS = sys.platform == "win32"

# Starts a chain of DEPTH more copies of itself, each writing its pid to PIDFILE and then
# sleeping. Off Windows every copy ignores SIGTERM, as a stubborn test server might.
TREE = """import os, signal, subprocess, sys, time
depth, pidfile = int(sys.argv[1]), sys.argv[2]
if os.name != "nt":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
with open(pidfile, "a") as f:
    f.write(f"{os.getpid()}\\n")
if depth:
    subprocess.Popen([sys.executable, __file__, str(depth - 1), pidfile])
time.sleep(600)
"""

# Stands in for the docker CLI: keeps container names in STATE, logs every call.
FAKE_DOCKER = """import json, os, pathlib, sys
here = pathlib.Path(os.environ["FAKE_DOCKER_DIR"])
state = here / "containers.json"
names = json.loads(state.read_text()) if state.exists() else ["someone-elses"]
args = sys.argv[1:]
with open(here / "calls.log", "a") as f:
    f.write(" ".join(args) + "\\n")
if args[:1] == ["run"]:
    names.append(args[args.index("--name") + 1])
elif args[:2] == ["rm", "-f"]:
    if os.environ.get("FAKE_DOCKER_RM_FAILS"):
        print("Error response from daemon: cannot remove container", file=sys.stderr)
        sys.exit(1)
    names = [n for n in names if n not in args[2:]]
elif args[:1] == ["ps"]:
    if "--filter" not in args:
        print("\\n".join(names))
state.write_text(json.dumps(names))
"""

# Starts a container named after the lbo run, as a Docker test script should, then hangs.
STARTS_CONTAINER = """import os, shutil, subprocess, time
subprocess.run([shutil.which("docker"), "run", "-d", "--name", os.environ["LBO_RUN_ID"], "img"])
time.sleep(600)
"""


def load_lbo():
    spec = importlib.util.spec_from_file_location("lbo", LBO)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def alive(pid):
    if WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                             text=True, errors="replace").stdout
        return str(pid) in out.split()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def kill(pid):
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def run(args, cwd, check=True, env=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env)
    if check and r.returncode:
        raise AssertionError(f"{args} failed:\n{r.stdout}\n{r.stderr}")
    return r


def lbo(cwd, *args, check=True):
    return run([sys.executable, str(LBO), *args], cwd, check=check)


def write(root, rel, text="x\n"):
    p = pathlib.Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


CONFIG = {
    "base_branch": "main",
    "default_level": 2,
    "size_limit_lines": 50,
    "module_depth": 2,
    "min_level_paths": {"backend/**": 2},
    "level_labels": {"chore": 0, "ui": 1, "backend": 2, "security": 3},
    "sensitive_paths": ["backend/app/auth/**"],
    "prod_hosts": ["live.example.com"],
    "forced_full": [],
    "suites": {
        "backend": {
            "cwd": "backend", "paths": ["backend/**"],
            "test_globs": ["backend/tests/test_*.py"],
            "forced_full": ["backend/conftest.py"],
            "always_run": ["backend/tests/test_auth.py"],
            "full": "pytest -q", "focused": "pytest -q {files}", "related": None,
        },
        "web": {
            "cwd": "web", "paths": ["web/src/**"],
            "test_globs": ["web/src/**/*.test.ts"],
            "forced_full": [], "always_run": [], "file_prefix": "--include ",
            "full": "vitest run", "focused": "vitest run {files}",
            "related": "vitest related {files}",
        },
    },
}


class LboTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="lbo-test-")
        self.repo = pathlib.Path(self.dir) / "repo"
        self.repo.mkdir()
        r = self.repo
        run(["git", "init", "-q", "-b", "main", "."], r)
        run(["git", "config", "user.email", "test@example.com"], r)
        run(["git", "config", "user.name", "test"], r)
        run(["git", "config", "core.autocrlf", "false"], r)
        write(r, "backend/app/services/billing_calc.py")
        write(r, "backend/app/auth/session.py")
        write(r, "backend/conftest.py")
        for name in ("billing_calc", "auth", "other", "third", "fourth", "fifth"):
            write(r, f"backend/tests/test_{name}.py", "def test_x(): pass\n")
        write(r, "backend/tests/test_live_site.py", "URL = 'https://live.example.com'\n")
        write(r, "web/src/(app)/card.ts")
        for name in ("card", "b", "c", "d"):
            write(r, f"web/src/(app)/{name}.test.ts")
        write(r, ".lbo/config.json", json.dumps(CONFIG))
        run(["git", "add", "-A"], r)
        run(["git", "commit", "-q", "-m", "base"], r)
        run(["git", "checkout", "-q", "-b", "lane"], r)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def level(self, *args):
        return json.loads(lbo(self.repo, "level", *args).stdout)

    def plan_for(self, tier):
        return json.loads(lbo(self.repo, "tests", "--tier", str(tier)).stdout)

    def suite(self, plan, name):
        return next(p for p in plan["plan"] if p["suite"] == name)

    def test_label_sets_the_level(self):
        write(self.repo, "web/src/(app)/card.ts", "y\n")
        self.assertEqual(self.level("--labels", "ui")["level"], 1)

    def test_backend_path_raises_a_ui_label(self):
        write(self.repo, "backend/app/services/billing_calc.py", "y\n")
        self.assertEqual(self.level("--labels", "ui")["level"], 2)

    def test_sensitive_path_forces_level_three(self):
        write(self.repo, "backend/app/auth/session.py", "y\n")
        out = self.level("--labels", "chore")
        self.assertEqual(out["level"], 3)
        self.assertTrue(any("sensitive" in r for r in out["reasons"]))

    def test_large_diff_and_refuted_assumption_each_add_one(self):
        write(self.repo, "web/src/(app)/card.ts", "\n".join(str(i) for i in range(80)) + "\n")
        self.assertEqual(self.level("--labels", "chore")["level"], 1)
        self.assertEqual(self.level("--labels", "chore", "--refuted")["level"], 2)

    def test_a_website_project_gets_no_review_whatever_the_diff(self):
        write(self.repo, ".lbo/config.json",
              json.dumps(dict(CONFIG, kind="website", min_level_paths={})))
        write(self.repo, "web/src/(app)/card.ts", "\n".join(str(i) for i in range(80)) + "\n")
        out = self.level("--labels", "security", "--refuted")
        self.assertEqual((out["level"], out["review"]), (0, "Gates only. No reviewer."))
        self.assertFalse(any("sensitive" in r for r in out["reasons"]))
        write(self.repo, "backend/app/auth/session.py", "y\n")
        out = self.level()
        self.assertEqual(out["level"], 0)
        self.assertTrue(any("backend/app/auth/session.py" in r and "it is an app" in r
                            for r in out["reasons"]))

    def test_a_website_gets_the_level_written_for_a_risky_file(self):
        floors = {"web/src/form/**": 1, "web/src/form/send.ts": 2}
        write(self.repo, ".lbo/config.json",
              json.dumps(dict(CONFIG, kind="website", min_level_paths=floors)))
        write(self.repo, "web/src/(app)/card.ts", "y\n")
        out = self.level("--labels", "security")
        self.assertEqual(out["level"], 0)
        self.assertEqual(out["reasons"],
                         ["project kind is website: no review rounds and no end pass unless the owner asks"])
        write(self.repo, "web/src/form/check.ts", "y\n")
        self.assertEqual(self.level()["level"], 1)
        write(self.repo, "web/src/form/send.ts", "y\n")
        out = self.level("--labels", "security", "--refuted")
        self.assertEqual((out["level"], out["max_rounds"]), (2, 1))
        self.assertIn("touches web/src/form/send.ts, raised to 2", out["reasons"])
        self.assertIn("this lane's files ask for level 2", out["reasons"][0])
        self.assertFalse(any("no review rounds" in r for r in out["reasons"]))

    def test_a_website_at_level_three_lists_sample_only_assumptions(self):
        write(self.repo, ".lbo/config.json", json.dumps(
            dict(CONFIG, kind="website", min_level_paths={"web/src/**": 3})))
        write(self.repo, ".lbo/findings.jsonl", json.dumps(
            {"type": "assumption", "ticket": "T-1", "n": 1,
             "verdict": "consistent-with-sample"}) + "\n")
        write(self.repo, "web/src/(app)/card.ts", "y\n")
        self.assertEqual(len(self.level("--ticket", "T-1")["open_assumptions"]), 1)

    def test_a_name_with_letters_git_would_quote_still_matches(self):
        write(self.repo, ".lbo/config.json", json.dumps(
            dict(CONFIG, kind="website", min_level_paths={"web/src/form/**": 3})))
        write(self.repo, "web/src/form/caf\u00e9.ts", "y\n")
        self.assertEqual(self.level()["level"], 3)
        run(["git", "add", "-A"], self.repo)
        run(["git", "commit", "-q", "-m", "x"], self.repo)
        self.assertEqual(self.level()["level"], 3)

    def test_focused_selection_matches_by_name_and_quotes_odd_paths(self):
        write(self.repo, "backend/app/services/billing_calc.py", "y\n")
        write(self.repo, "web/src/(app)/card.ts", "y\n")
        plan = self.plan_for(1)
        be = self.suite(plan, "backend")
        self.assertEqual(be["scope"], "focused")
        self.assertEqual(be["commands"], ["pytest -q tests/test_billing_calc.py"])
        web = self.suite(plan, "web")
        self.assertIn('--include "src/(app)/card.test.ts"', web["commands"][0])
        self.assertTrue(web["commands"][1].startswith("vitest related"))

    def test_forced_full_path_returns_the_full_suite(self):
        write(self.repo, "backend/conftest.py", "y\n")
        be = self.suite(self.plan_for(1), "backend")
        self.assertEqual((be["scope"], be["commands"]), ("full", ["pytest -q"]))

    def test_tier_two_adds_always_run_and_tier_three_runs_everything(self):
        write(self.repo, "backend/app/services/billing_calc.py", "y\n")
        be = self.suite(self.plan_for(2), "backend")
        self.assertIn("tests/test_auth.py", be["commands"][0])
        self.assertTrue(all(p["scope"] == "full" for p in self.plan_for(3)["plan"]))

    def test_test_files_naming_a_production_host_are_never_selected(self):
        write(self.repo, "backend/tests/test_live_site.py", "URL = 'https://live.example.com/x'\n")
        plan = self.plan_for(1)
        cmds = " ".join(c for p in plan["plan"] for c in p["commands"])
        self.assertNotIn("test_live_site", cmds)
        self.assertTrue(any("production host" in n for n in plan["notes"]))

    def test_unmapped_source_files_are_reported(self):
        write(self.repo, "backend/app/services/brand_new_thing.py")
        be = self.suite(self.plan_for(1), "backend")
        self.assertIn("backend/app/services/brand_new_thing.py", be["unmapped"])

    def test_run_records_pass_fail_and_proof_runs(self):
        py = sys.executable
        ok = lbo(self.repo, "run", "--name", "ok", "--", f'"{py}" -c "print(42)"')
        self.assertIn("PASSED", ok.stdout)
        bad = lbo(self.repo, "run", "--name", "bad", "--", f'"{py}" -c "raise SystemExit(2)"',
                  check=False)
        self.assertEqual(bad.returncode, 1)
        proof = lbo(self.repo, "run", "--name", "proof", "--expect-fail", "--",
                    f'"{py}" -c "raise SystemExit(1)"')
        self.assertIn("FAILED AS EXPECTED", proof.stdout)
        vacuous = lbo(self.repo, "run", "--name", "vac", "--expect-fail", "--",
                      f'"{py}" -c "print(1)"', check=False)
        self.assertEqual(vacuous.returncode, 1)
        rows = [json.loads(x) for x in
                (self.repo / ".lbo" / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["ok"] for r in rows], [True, False, True, False])

    def full(self, name, *extra, check=True):
        return lbo(self.repo, "run", "--name", name, "--scope", "full", *extra, "--",
                   f'"{sys.executable}" -c "print(1)"', check=check)

    def runs(self):
        return [json.loads(x) for x in
                (self.repo / ".lbo" / "runs.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_second_full_run_in_a_day_needs_a_reason(self):
        self.full("release")
        refused = self.full("again", check=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("full run has already been made today", refused.stderr)
        self.assertIn("--reason", refused.stderr)
        self.assertEqual(len(self.runs()), 1)
        self.full("again", "--reason", "release run hit a docker timeout")
        self.assertEqual(self.runs()[-1]["reason"], "release run hit a docker timeout")
        self.assertIn("2  lane  [release run hit a docker timeout]", lbo(self.repo, "report").stdout)

    def test_the_full_run_limit_is_per_project_and_only_for_full_scope(self):
        self.full("a")
        run(["git", "checkout", "-q", "-b", "other-lane"], self.repo)
        self.assertEqual(self.full("b", check=False).returncode, 1)
        run(["git", "checkout", "-q", "lane"], self.repo)
        lbo(self.repo, "run", "--name", "f", "--scope", "focused", "--", f'"{sys.executable}" -c "print(1)"')
        lbo(self.repo, "run", "--name", "p", "--expect-fail", "--scope", "full", "--",
            f'"{sys.executable}" -c "raise SystemExit(1)"')

    def test_round_caps_follow_the_level(self):
        write(self.repo, "f.json", "[]")
        f = str(self.repo / "f.json")
        lbo(self.repo, "finding", "import", f, "--round", "1", "--reviewer", "codex", "--level", "2")
        over = lbo(self.repo, "finding", "import", f, "--round", "2", "--reviewer", "codex",
                   "--level", "2", check=False)
        self.assertEqual(over.returncode, 1)
        self.assertIn("over the cap of 1", over.stderr)
        lbo(self.repo, "finding", "import", f, "--round", "2", "--reviewer", "gemini", "--level", "3")
        self.assertEqual(lbo(self.repo, "finding", "import", f, "--round", "3", "--reviewer", "codex",
                             check=False).returncode, 1)
        lbo(self.repo, "finding", "import", f, "--round", "3", "--reviewer", "codex",
            "--over-cap", "Jason")

    def test_several_arguments_reach_the_program_literally(self):
        lbo_mod = load_lbo()
        args = ["prog", "a b", "it's", '"dq"']
        expected = (subprocess.list2cmdline(args) if WINDOWS else " ".join(
            ["prog", "'a b'", "'it'\"'\"'s'", "'\"dq\"'"]))
        self.assertEqual(lbo_mod.command_line(args), expected)
        self.assertEqual(lbo_mod.command_line(["echo $HOME | wc"]), "echo $HOME | wc")

    @unittest.skipIf(WINDOWS, "cmd.exe has no literal quoting for | and ; (Windows keeps list2cmdline)")
    def test_several_arguments_are_not_expanded_by_the_shell(self):
        script = pathlib.Path(self.dir) / "argv.py"
        out = pathlib.Path(self.dir) / "argv.json"
        script.write_text("import json, sys\nopen(sys.argv[1], 'w').write(json.dumps(sys.argv[2:]))\n",
                          encoding="utf-8")
        odd = ["a b", "it's", '"dq"', "$HOME", "x;touch pwned", "p|q", "*", "`id`", "$(id)", "~"]
        lbo(self.repo, "run", "--name", "argv", "--", sys.executable, str(script), str(out), *odd)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), odd)
        self.assertFalse((self.repo / "pwned").exists())

    def test_timeout_stops_the_command_and_everything_it_started(self):
        tree = pathlib.Path(self.dir) / "tree.py"
        pids = pathlib.Path(self.dir) / "pids.txt"
        tree.write_text(TREE, encoding="utf-8")
        found = []
        try:
            r = lbo(self.repo, "run", "--name", "tree", "--timeout", "0.1", "--",
                    sys.executable, str(tree), "2", str(pids), check=False)
            self.assertIn("TIMED OUT", r.stdout)
            found = [int(x) for x in pids.read_text().split()]
            self.assertEqual(len(found), 3, "the child and grandchild never started")
            time.sleep(1)
            self.assertEqual([p for p in found if alive(p)], [])
        finally:
            for p in found:
                kill(p)

    def fake_docker_run(self, extra_env=None):
        """Time out a command that starts a container through a stand-in docker CLI."""
        fake = pathlib.Path(self.dir) / "fakebin"
        fake.mkdir()
        (fake / "fake_docker.py").write_text(FAKE_DOCKER, encoding="utf-8")
        if WINDOWS:
            (fake / "docker.cmd").write_text(f'@"{sys.executable}" "%~dp0fake_docker.py" %*\r\n',
                                             encoding="utf-8")
        else:
            exe = fake / "docker"
            exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}/fake_docker.py" "$@"\n',
                           encoding="utf-8")
            exe.chmod(0o755)
        script = pathlib.Path(self.dir) / "starts_container.py"
        script.write_text(STARTS_CONTAINER, encoding="utf-8")
        env = dict(os.environ, FAKE_DOCKER_DIR=str(fake),
                   PATH=str(fake) + os.pathsep + os.environ.get("PATH", ""), **(extra_env or {}))
        r = run([sys.executable, str(LBO), "run", "--name", "Backend Docker", "--timeout", "0.1",
                 "--", sys.executable, str(script)], self.repo, check=False, env=env)
        self.assertIn("TIMED OUT", r.stdout)
        return r, fake

    def test_timeout_removes_containers_named_after_the_run(self):
        r, fake = self.fake_docker_run()
        self.assertIn("removed containers left by the run: lbo-backend-docker-", r.stdout)
        calls = (fake / "calls.log").read_text(encoding="utf-8")
        started = next(x for x in calls.splitlines() if x.startswith("run")).split()[-2]
        self.assertTrue(started.startswith("lbo-backend-docker-"), started)
        self.assertIn(f"rm -f {started}", calls)
        self.assertEqual(json.loads((fake / "containers.json").read_text()), ["someone-elses"])
        row = json.loads((self.repo / ".lbo" / "runs.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(row["run_id"], started)

    def test_a_failed_container_removal_is_reported_not_claimed(self):
        r, fake = self.fake_docker_run({"FAKE_DOCKER_RM_FAILS": "1"})
        self.assertNotIn("removed containers", r.stdout)
        self.assertIn("WARNING: container cleanup failed, still there: lbo-backend-docker-", r.stdout)
        self.assertIn("cannot remove container", r.stdout)

    def test_findings_dispositions_and_report(self):
        f = self.repo / "round1.json"
        f.write_text(json.dumps({"findings": [
            {"severity": "High", "class": "semantic", "file": "a.py", "title": "race on insert"},
            {"severity": "low", "class": "pattern", "file": "b.py", "title": "naive utcnow"}]}),
            encoding="utf-8")
        out = lbo(self.repo, "finding", "import", str(f), "--round", "1", "--reviewer", "rev-a")
        fid = out.stdout.splitlines()[1].split()[0]
        lbo(self.repo, "finding", "dispose", "--id", fid, "--real", "no", "--became", "declined")
        empty = self.repo / "round2.json"
        empty.write_text("[]", encoding="utf-8")
        lbo(self.repo, "finding", "import", str(empty), "--round", "2", "--reviewer", "rev-a")
        lbo(self.repo, "escape", "--test", "tests/test_x.py", "--reason", "template change")
        report = lbo(self.repo, "report").stdout
        self.assertIn("median 2, max 2", report)
        self.assertIn("rev-a         2 /   1 /   1", report)
        self.assertIn("Test selection escapes: 1", report)

    def test_worktrees_removes_only_merged_and_clean(self):
        run(["git", "checkout", "-q", "main"], self.repo)
        base = pathlib.Path(self.dir)
        run(["git", "worktree", "add", "-q", "-b", "done", str(base / "wt-done")], self.repo)
        run(["git", "worktree", "add", "-q", "-b", "open", str(base / "wt-open")], self.repo)
        run(["git", "worktree", "add", "-q", "-b", "dirty", str(base / "wt-dirty")], self.repo)
        write(base / "wt-open", "new.txt")
        run(["git", "add", "-A"], base / "wt-open")
        run(["git", "commit", "-q", "-m", "unmerged work"], base / "wt-open")
        write(base / "wt-dirty", "scratch.txt")
        listing = lbo(self.repo, "worktrees").stdout
        self.assertIn("1 safe to remove, 2 kept", listing)
        self.assertIn("Nothing was removed", listing)
        lbo(self.repo, "worktrees", "--remove")
        self.assertFalse((base / "wt-done").exists())
        self.assertTrue((base / "wt-open").exists())
        self.assertTrue((base / "wt-dirty" / "scratch.txt").exists())

    def test_lane_worktree_reads_the_main_checkout_config(self):
        run(["git", "checkout", "-q", "main"], self.repo)
        run(["git", "rm", "-q", "--cached", ".lbo/config.json"], self.repo)
        run(["git", "commit", "-q", "-m", "untrack config"], self.repo)
        wt = pathlib.Path(self.dir) / "wt-lane"
        run(["git", "worktree", "add", "-q", "-b", "lane2", str(wt)], self.repo)
        self.assertFalse((wt / ".lbo" / "config.json").exists())
        write(wt, "web/src/(app)/card.ts", "y\n")
        out = json.loads(lbo(wt, "level", "--labels", "ui").stdout)
        self.assertEqual(out["level"], 1)

    # ------------------------------------------------------------ evidence ledger

    def findings_rows(self):
        p = self.repo / ".lbo" / "findings.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]

    def import_reply(self, reply, rnd, reviewer, *extra, name="reply.json"):
        f = self.repo / name
        f.write_text(json.dumps(reply), encoding="utf-8")
        return lbo(self.repo, "finding", "import", str(f), "--round", str(rnd),
                   "--reviewer", reviewer, *extra)

    def table_rows(self, report):
        """Each report line as its whitespace-separated words, to compare without padding."""
        return [ln.split() for ln in report.splitlines()]

    def test_import_keeps_detail_fix_line_level_and_support(self):
        self.import_reply({"findings": [
            {"severity": "high", "class": "semantic", "file": "a.py", "line": 7,
             "title": "line field", "detail": "d" * 3000, "fix": "f" * 3000},
            {"severity": "low", "file": "b.py:12", "title": "file suffix"},
            {"severity": "low", "title": "path in detail", "detail": "see src/x.py:40 for it"},
            {"severity": "low", "file": "c.py", "title": "no line"}]},
            1, "codex", "--level", "3")
        rows = {r["title"]: r for r in self.findings_rows() if r["type"] == "finding"}
        a = rows["line field"]
        self.assertEqual((a["line"], a["file"], a["supported"], a["level"]), (7, "a.py", True, 3))
        self.assertEqual((len(a["detail"]), len(a["fix"])), (2000, 2000))
        b = rows["file suffix"]
        self.assertEqual((b["file"], b["line"], b["supported"]), ("b.py", 12, True))
        self.assertTrue(rows["path in detail"]["supported"])
        c = rows["no line"]
        self.assertFalse(c["supported"])
        self.assertNotIn("line", c)
        self.assertEqual(c["level"], 3)

    def test_import_without_level_stores_none_and_clean_round_gets_level(self):
        self.import_reply([{"title": "t", "file": "a.py", "line": 1}], 1, "codex")
        self.assertNotIn("level", self.findings_rows()[0])
        self.import_reply([], 1, "gemini", "--level", "3", name="empty.json")
        clean = self.findings_rows()[-1]
        self.assertEqual((clean["type"], clean["level"]), ("clean-round", 3))

    def test_finding_add_takes_a_line_and_marks_support(self):
        lbo(self.repo, "finding", "add", "--round", "1", "--reviewer", "codex", "--severity",
            "low", "--file", "a.py", "--line", "9", "--title", "t")
        row = self.findings_rows()[0]
        self.assertEqual((row["line"], row["supported"]), (9, True))

    def test_a_verdict_in_the_reply_is_recorded_and_reported(self):
        self.import_reply({"verdict": "Not Yet", "why": "races remain", "findings": []},
                          2, "codex", "--level", "3")
        self.import_reply({"verdict": "dazzled", "findings": []}, 2, "gemini", name="g.json")
        v = [r for r in self.findings_rows() if r["type"] == "verdict"]
        self.assertEqual([(r["reviewer"], r["verdict"], r["level"]) for r in v],
                         [("codex", "not-yet", 3), ("gemini", "unrecorded", None)])
        self.assertEqual(v[0]["why"], "races remain")
        report = lbo(self.repo, "report").stdout
        rows = self.table_rows(report)
        self.assertIn("codex impressed 0, not yet 1, annoyed 0".split(), rows)
        self.assertIn("gemini impressed 0, not yet 0, annoyed 0, unrecorded 1".split(), rows)

    def test_dispose_severity_corrects_the_counts_and_is_counted(self):
        out = self.import_reply({"findings": [
            {"severity": "high", "file": "a.py", "line": 1, "title": "inflated"},
            {"severity": "low", "file": "a.py", "line": 2, "title": "understated"}]},
            1, "codex", "--level", "3")
        ids = [x.split()[0] for x in out.stdout.splitlines()[1:]]
        before = lbo(self.repo, "report").stdout
        self.assertIn(["3", "1", "codex", "2", "1", "0"], self.table_rows(before))
        lbo(self.repo, "finding", "dispose", "--id", ids[0], "--real", "yes", "--severity", "medium")
        report = lbo(self.repo, "report").stdout
        self.assertIn(["3", "1", "codex", "2", "0", "0"], self.table_rows(report))
        self.assertIn(["codex", "2", "/", "0", "/", "0"], self.table_rows(report))
        self.assertIn(["codex", "raised", "0,", "lowered", "1"], self.table_rows(report))
        lbo(self.repo, "finding", "dispose", "--id", ids[1], "--real", "yes", "--severity", "high")
        again = lbo(self.repo, "report").stdout
        self.assertIn(["codex", "raised", "1,", "lowered", "1"], self.table_rows(again))
        self.assertIn(["codex", "2", "/", "1", "/", "0"], self.table_rows(again))

    def test_old_rows_without_the_new_fields_still_report(self):
        old = [{"type": "finding", "id": "abc12345", "at": "2026-12-01T00:00:00+00:00",
                "lane": "lane", "round": 1, "reviewer": "codex", "severity": "high",
                "class": "semantic", "file": "a.py", "title": "old"},
               {"type": "clean-round", "at": "2026-12-01T00:00:00+00:00", "lane": "lane",
                "round": 2, "reviewer": "codex"}]
        write(self.repo, ".lbo/findings.jsonl", "".join(json.dumps(r) + "\n" for r in old))
        report = lbo(self.repo, "report").stdout
        rows = self.table_rows(report)
        self.assertIn(["codex", "1", "/", "1", "/", "0"], rows)
        self.assertIn(["codex", "0", "0", "1"], rows)
        self.assertIn(["unknown", "1", "codex", "1", "1", "0"], rows)
        self.assertIn(["unknown", "2", "codex", "0", "0", "0"], rows)
        self.assertIn(["none", "recorded"], rows)

    def write_assumptions(self, items, name="assume.json"):
        f = self.repo / name
        f.write_text(json.dumps(items), encoding="utf-8")
        return str(f)

    def test_assume_import_normalizes_verdicts_and_warns_on_an_invalid_one(self):
        f = self.write_assumptions([
            {"n": 1, "verdict": " Verified ", "evidence": "db/schema.sql:4"},
            {"n": 2, "verdict": "Consistent with sample", "evidence": "5 rows"},
            {"n": 3, "verdict": "mostly", "evidence": "?"},
            {"n": 4, "verdict": "refuted", "evidence": "app.py:9 says otherwise"},
            {"verdict": "verified"}])
        r = lbo(self.repo, "assume", "import", f, "--ticket", "IDEA-1")
        rows = [x for x in self.findings_rows() if x["type"] == "assumption"]
        self.assertEqual([(x["n"], x["verdict"]) for x in rows],
                         [(1, "verified"), (2, "consistent-with-sample"), (3, "unknown"),
                          (4, "refuted")])
        self.assertEqual((rows[0]["checker"], rows[0]["after_coding"], rows[0]["ticket"]),
                         ("codex", False, "IDEA-1"))
        self.assertIn("'mostly', stored as unknown", r.stderr)
        self.assertIn("no usable", r.stderr)
        self.assertIn("[refuted] 4: app.py:9 says otherwise", r.stdout)
        self.assertIn("[consistent-with-sample] 2: 5 rows", r.stdout)
        self.assertNotIn("[verified]", r.stdout)

    def ledger(self, *rows):
        write(self.repo, ".lbo/findings.jsonl", "".join(json.dumps(r) + "\n" for r in rows))

    def test_latest_assumption_follows_time_not_file_order(self):
        base = {"type": "assumption", "ticket": "T-1", "lane": "l", "n": 1, "evidence": "",
                "checker": "codex"}
        self.ledger(
            dict(base, verdict="refuted", after_coding=True, at="2026-12-11T12:00:00+00:00"),
            dict(base, verdict="verified", after_coding=False, at="2026-12-11T11:00:00+00:00"))
        self.assertIn("#1  refuted", lbo(self.repo, "assume", "list").stdout)
        write(self.repo, "web/src/(app)/card.ts", "y\n")
        self.assertEqual(self.level("--labels", "ui", "--ticket", "T-1")["level"], 2)

    def test_latest_disposition_follows_time_not_file_order(self):
        finding = {"type": "finding", "id": "f1", "at": "2026-12-11T09:00:00+00:00", "lane": "l",
                   "round": 1, "reviewer": "codex", "severity": "high", "class": "semantic",
                   "file": "a.py", "title": "t"}
        disp = {"type": "disposition", "id": "f1", "real": "yes", "became": "fix", "note": ""}
        self.ledger(finding,
                    dict(disp, severity="low", at="2026-12-11T12:00:00+00:00"),
                    dict(disp, severity="critical", at="2026-12-11T11:00:00+00:00"))
        report = lbo(self.repo, "report").stdout
        self.assertIn(["codex", "1", "/", "0", "/", "0"], self.table_rows(report))

    def test_malformed_assumption_rows_are_skipped_with_a_warning(self):
        good = {"type": "assumption", "ticket": "T-1", "lane": "l", "n": 1, "verdict": "unknown",
                "evidence": "e", "checker": "codex", "after_coding": False,
                "at": "2026-12-11T10:00:00+00:00"}
        self.ledger(good,
                    {"type": "assumption", "ticket": "T-1", "n": 1},
                    {"type": "assumption", "ticket": "T-1", "n": [], "verdict": "refuted"},
                    {"type": "assumption", "n": 2, "verdict": "refuted"},
                    {"type": "assumption", "ticket": "T-1", "n": 3, "verdict": "bogus"})
        for args in (("assume", "list"), ("report",), ("level", "--ticket", "T-1")):
            r = lbo(self.repo, *args)
            self.assertIn("4 malformed assumption rows", r.stderr)
        self.assertIn("#1  unknown", lbo(self.repo, "assume", "list").stdout)
        self.assertEqual(self.level("--ticket", "T-1")["open_assumptions"][0]["n"], 1)

    def test_assume_list_shows_the_latest_verdict(self):
        first = self.write_assumptions([{"n": 1, "verdict": "unknown", "evidence": "no schema"},
                                        {"n": 2, "verdict": "verified", "evidence": "x"}])
        lbo(self.repo, "assume", "import", first, "--ticket", "IDEA-1")
        second = self.write_assumptions([{"n": 1, "verdict": "verified", "evidence": "now seen"}],
                                        "second.json")
        lbo(self.repo, "assume", "import", second, "--ticket", "IDEA-1", "--checker", "claude")
        lbo(self.repo, "assume", "import", second, "--ticket", "IDEA-2")
        out = lbo(self.repo, "assume", "list", "--ticket", "IDEA-1").stdout.splitlines()
        self.assertEqual(len(out), 2)
        self.assertTrue(out[0].startswith("IDEA-1  #1  verified  (claude)"), out[0])
        self.assertIn("IDEA-2", lbo(self.repo, "assume", "list").stdout)
        report = lbo(self.repo, "report").stdout
        self.assertIn("## Assumptions (3 checked", report)
        self.assertIn("Refuted or unknown: 0 of 3 (0%)", report)

    def test_level_with_a_ticket_reads_the_ledger(self):
        write(self.repo, "web/src/(app)/card.ts", "y\n")
        late = self.write_assumptions([{"n": 3, "verdict": "refuted", "evidence": "x"}])
        lbo(self.repo, "assume", "import", late, "--ticket", "T-1", "--after-coding")
        early = self.write_assumptions([{"n": 1, "verdict": "refuted", "evidence": "x"}], "e.json")
        lbo(self.repo, "assume", "import", early, "--ticket", "T-2")
        self.assertEqual(self.level("--labels", "ui")["level"], 1)
        out = self.level("--labels", "ui", "--ticket", "T-1")
        self.assertEqual(out["level"], 2)
        self.assertTrue(any("assumption 3 refuted after coding began (ledger)" in x
                            for x in out["reasons"]))
        self.assertEqual(self.level("--labels", "ui", "--ticket", "T-2")["level"], 1)
        self.assertEqual(self.level("--labels", "ui", "--ticket", "T-1", "--refuted")["level"], 2)
        fixed = self.write_assumptions([{"n": 3, "verdict": "verified", "evidence": "y"}], "f.json")
        lbo(self.repo, "assume", "import", fixed, "--ticket", "T-1")
        self.assertEqual(self.level("--labels", "ui", "--ticket", "T-1")["level"], 1)

    def test_open_assumptions_include_sample_only_claims_at_level_three_only(self):
        f = self.write_assumptions([
            {"n": 1, "verdict": "unknown", "evidence": "no data"},
            {"n": 2, "verdict": "consistent-with-sample", "evidence": "5 rows"},
            {"n": 3, "verdict": "verified", "evidence": "constraint"}])
        lbo(self.repo, "assume", "import", f, "--ticket", "T-1")
        write(self.repo, "web/src/(app)/card.ts", "y\n")
        low = self.level("--labels", "ui", "--ticket", "T-1")
        self.assertEqual(low["level"], 1)
        self.assertEqual([x["n"] for x in low["open_assumptions"]], [1])
        write(self.repo, "backend/app/auth/session.py", "y\n")
        high = self.level("--labels", "ui", "--ticket", "T-1")
        self.assertEqual(high["level"], 3)
        self.assertEqual([x["n"] for x in high["open_assumptions"]], [1, 2])
        self.assertEqual(self.level("--labels", "ui")["open_assumptions"], [])

    def invariants(self, text, check=True):
        write(self.repo, ".lbo/invariants.md", text)
        return lbo(self.repo, "invariants", "check", check=check)

    def test_invariants_check_rejects_files_outside_the_repo(self):
        outside = pathlib.Path(self.dir) / "outside.py"
        outside.write_text("x = 1\n", encoding="utf-8")
        r = self.invariants("- Climbs out. ../outside.py\n"
                            f"- Absolute. {outside.as_posix()}\n", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("2 invariant lines checked, 2 without", r.stdout)
        ok = self.invariants("- Inside. backend/../backend/tests/test_auth.py\n")
        self.assertIn("1 invariant lines checked, 0 without", ok.stdout)

    def test_invariants_check_reads_parentheses_and_quoted_spaces(self):
        r = self.invariants("- Route group. web/src/(app)/card.test.ts\n"
                            "- Wrapped (see backend/tests/test_auth.py) here.\n"
                            "- Linked [the test](backend/tests/test_other.py).\n")
        self.assertIn("3 invariant lines checked, 0 without", r.stdout)
        write(self.repo, "backend/tests/my test.py")
        r = self.invariants("- Spaces. `backend/tests/my test.py`\n"
                            "- Gone. \"backend/tests/not here.py\"\n", check=False)
        self.assertIn("2 invariant lines checked, 1 without", r.stdout)
        self.assertIn("line 2:", r.stdout)

    def test_invariants_check_passes_existing_tests_and_fails_missing_ones(self):
        r = self.invariants("# Invariants\n\nProse naming backend/tests/missing.py is ignored.\n\n"
                            "- One writer per balance. Test: backend/tests/test_billing_calc.py::test_x\n"
                            "* Scoped by tenant, see `backend/tests/test_auth.py:1`.\n"
                            "1. Windows form backend\\tests\\test_other.py works too.\n")
        self.assertIn("3 invariant lines checked, 0 without", r.stdout)
        r = self.invariants("# Invariants\n\n- Fine. backend/tests/test_auth.py\n"
                            "- Gone. Test: backend/tests/test_nope.py::test_y\n"
                            "- No test named at all.\n"
                            "- Escapes the repo ../../etc/passwd.txt\n", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("line 4: none of backend/tests/test_nope.py exists", r.stdout)
        self.assertIn("line 5: no test file path named", r.stdout)
        self.assertIn("line 6:", r.stdout)
        self.assertNotIn("line 3:", r.stdout)
        self.assertIn("4 invariant lines checked, 3 without", r.stdout)

    def test_invariants_check_with_no_file_says_so_and_passes(self):
        r = lbo(self.repo, "invariants", "check")
        self.assertEqual(r.returncode, 0)
        self.assertIn("No .lbo/invariants.md: nothing to check.", r.stdout)

    def test_invariants_check_falls_back_to_the_main_checkout(self):
        write(self.repo, ".lbo/invariants.md", "- Gone. backend/tests/test_nope.py\n")
        run(["git", "checkout", "-q", "main"], self.repo)
        wt = pathlib.Path(self.dir) / "wt-inv"
        run(["git", "worktree", "add", "-q", "-b", "lane3", str(wt)], self.repo)
        r = lbo(wt, "invariants", "check", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("1 invariant lines checked, 1 without", r.stdout)

    def test_escapes_are_shown_over_the_number_of_full_runs(self):
        lbo(self.repo, "escape", "--test", "t.py", "--reason", "r")
        report = lbo(self.repo, "report").stdout
        self.assertIn("Test selection escapes: 1 over 0 full runs\n", report)
        self.assertIn("Test selection is not yet tested: fewer than 5 full runs recorded.", report)
        write(self.repo, ".lbo/config.json", json.dumps(dict(CONFIG, escape_min_full_runs=1)))
        self.full("release")
        report = lbo(self.repo, "report").stdout
        self.assertIn("Test selection escapes: 1 over 1 full runs", report)
        self.assertNotIn("not yet tested", report)
        write(self.repo, ".lbo/config.json", json.dumps(dict(CONFIG, escape_min_full_runs=2)))
        self.assertIn("fewer than 2 full runs recorded", lbo(self.repo, "report").stdout)


if __name__ == "__main__":
    unittest.main()
