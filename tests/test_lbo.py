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
        write(self.repo, ".lbo/config.json", json.dumps(dict(CONFIG, kind="website")))
        write(self.repo, "web/src/(app)/card.ts", "\n".join(str(i) for i in range(80)) + "\n")
        out = self.level("--labels", "security", "--refuted")
        self.assertEqual((out["level"], out["review"]), (0, "Gates only. No reviewer."))
        self.assertFalse(any("sensitive" in r for r in out["reasons"]))
        write(self.repo, "backend/app/auth/session.py", "y\n")
        out = self.level()
        self.assertEqual(out["level"], 0)
        self.assertTrue(any("backend/app/auth/session.py" in r and "it is an app" in r
                            for r in out["reasons"]))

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


if __name__ == "__main__":
    unittest.main()
