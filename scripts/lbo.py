#!/usr/bin/env python3
"""lbo: helper for lean build orchestration. Standard library only.

Run from inside a project's git checkout (any worktree):

  python lbo.py init                       create .lbo/ with a config to fill in
  python lbo.py level --labels ui,bounded  which review level this lane gets
  python lbo.py tests --tier 1             which tests to run for this diff
  python lbo.py run --name be-t1 -- CMD    run CMD to completion, log it, print the tail
  python lbo.py finding import FILE ...    log a reviewer's findings (JSON)
  python lbo.py finding add ...            log one finding
  python lbo.py finding dispose ...        record what happened to a finding
  python lbo.py assume import FILE --ticket K  log the assumption check's verdicts
  python lbo.py assume list [--ticket K]   the latest verdict per assumption
  python lbo.py invariants check           each invariants line must name an existing test file
  python lbo.py escape --test X --reason Y log a test the selector wrongly skipped
  python lbo.py report                     rounds, finding classes, test hours
  python lbo.py worktrees [--sizes]        which lane worktrees are safe to remove
  python lbo.py worktrees --remove         remove the merged, clean ones
"""
import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

CLASSES = ["pattern", "convention", "semantic", "test-gap", "unclassified"]
SEVERITIES = ["critical", "high", "medium", "low"]
GENERIC_STEMS = {"index", "utils", "util", "types", "main", "app", "base", "common",
                 "helpers", "config", "constants", "models", "schemas", "page", "route",
                 "layout", "__init__", "conftest", "setup"}
REVIEW = {
    0: "Gates only. No reviewer.",
    1: "One round by Codex (a different vendor from the coder).",
    2: "One round by Codex (a different vendor from the coder).",
    3: "At most two rounds: Codex, then one end pass by a second vendor (Gemini; z.ai while Gemini has no credits).",
}
# Review rounds allowed per level. Past the cap, an open critical or high finding or a live
# exposure goes to Jason; medium and low findings become follow-up tickets.
ROUND_CAP = {0: 0, 1: 1, 2: 1, 3: 2}
MAX_ROUND_CAP = max(ROUND_CAP.values())


def sh(args, cwd=None):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=cwd)
    return r.returncode, r.stdout


_root = None


def root():
    global _root
    if _root is None:
        code, out = sh(["git", "rev-parse", "--show-toplevel"])
        if code:
            sys.exit("lbo: not inside a git repository")
        _root = pathlib.Path(out.strip())
    return _root


def git(*args):
    return sh(["git", *args], cwd=root())[1]


def lbo_dir():
    return root() / ".lbo"


def load_cfg():
    p = lbo_dir() / "config.json"
    if not p.exists():
        # A lane worktree without its own copy uses the main checkout's config.
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()
        alt = pathlib.Path(common).parent / ".lbo" / "config.json" if common else None
        if alt and alt.exists():
            p = alt
        else:
            sys.exit("lbo: no .lbo/config.json here or in the main checkout. Run: python lbo.py init")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"lbo: .lbo/config.json is not valid JSON: {e}")


def branch():
    return git("rev-parse", "--abbrev-ref", "HEAD").strip() or "unknown"


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def append(name, row):
    lbo_dir().mkdir(exist_ok=True)
    for aux, text in ((".gitattributes", "*.jsonl merge=union\n"), (".gitignore", "runs/\n")):
        if not (lbo_dir() / aux).exists():
            (lbo_dir() / aux).write_text(text, encoding="utf-8", newline="\n")
    with open(lbo_dir() / name, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_rows(name):
    p = lbo_dir() / name
    rows = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return rows


def glob_re(pat):
    out, i = "", 0
    while i < len(pat):
        if pat[i:i + 3] == "**/":
            out += "(?:.*/)?"
            i += 3
        elif pat[i:i + 2] == "**":
            out += ".*"
            i += 2
        elif pat[i] == "*":
            out += "[^/]*"
            i += 1
        elif pat[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pat[i])
            i += 1
    return re.compile("^" + out + "$")


def hit(path, pats):
    return any(glob_re(p).match(path) for p in pats)


def changed(base):
    """Files that differ from the merge base with `base`, including uncommitted and untracked."""
    mb = git("merge-base", base, "HEAD").strip()
    if not mb:
        sys.exit(f"lbo: cannot find a merge base with '{base}'. Pass --base or fix base_branch.")
    files = set()
    # -z: otherwise git quotes a name with other than plain letters, and no glob matches it.
    for args in (["diff", "--name-only", "-z", mb], ["ls-files", "--others", "--exclude-standard", "-z"]):
        files.update(x for x in git(*args).split("\0") if x)
    return sorted(f for f in files if not f.startswith(".lbo/")), mb


def diff_size(mb):
    n = 0
    for line in git("diff", "--numstat", mb).splitlines():
        p = line.split("\t")
        if len(p) >= 3 and p[0].isdigit() and p[1].isdigit() and not p[2].startswith(".lbo/"):
            n += int(p[0]) + int(p[1])
    return n


# ---------------------------------------------------------------- init

def cmd_init(a):
    d = lbo_dir()
    d.mkdir(exist_ok=True)
    made = []
    cfg = d / "config.json"
    if not cfg.exists():
        tpl = pathlib.Path(__file__).resolve().parent.parent / "templates" / "lbo.config.json"
        shutil.copyfile(tpl, cfg)
        made.append("config.json (edit it: suites, sensitive paths, always-run tests)")
    for name, text in ((".gitattributes", "*.jsonl merge=union\n"), (".gitignore", "runs/\n")):
        if not (d / name).exists():
            (d / name).write_text(text, encoding="utf-8", newline="\n")
            made.append(name)
    inv = d / "invariants.md"
    if not inv.exists():
        inv.write_text("# Invariants\n\nOne line per rule the code relies on, with the test that "
                       "proves it. Reviewers are pointed here and told not to re-raise these.\n",
                       encoding="utf-8", newline="\n")
        made.append("invariants.md")
    print("Created in .lbo/: " + (", ".join(made) if made else "nothing, all present"))
    print("Commit .lbo/ (config, invariants, findings.jsonl, runs.jsonl). Run logs are ignored.")


# ---------------------------------------------------------------- level

def path_floor(cfg, files, level, reasons):
    for pat, floor in cfg.get("min_level_paths", {}).items():
        if level < floor and any(hit(f, [pat]) for f in files):
            level = floor
            reasons.append(f"touches {pat}, raised to {floor}")
    return level


def cmd_level(a):
    cfg = load_cfg()
    ticket = latest_assumptions(read_rows("findings.jsonl"), a.ticket) if a.ticket else {}
    files, mb = changed(a.base or cfg.get("base_branch", "main"))
    sens = [f for f in files if hit(f, cfg.get("sensitive_paths", []))]
    more = f" and {len(sens) - 8} more" if len(sens) > 8 else ""
    touched = "sensitive paths touched: " + ", ".join(sens[:8]) + more
    if cfg.get("kind") == "website":
        reasons = []
        level = path_floor(cfg, files, 0, reasons)
        reasons.insert(0, f"project kind is website, but this lane's files ask for level {level}: "
                          "review as that level says" if level else
                          "project kind is website: no review rounds and no end pass unless the owner asks")
        if sens:
            reasons.append(touched + ". If the site now has a dashboard, sign-in or app side, "
                           'it is an app: remove "kind" from .lbo/config.json')
        print_level(level, files, diff_size(mb), reasons, open_assumptions(ticket, level))
        return
    labels = [x.strip().lower() for x in (a.labels or "").split(",") if x.strip()]
    table = {k.lower(): v for k, v in cfg.get("level_labels", {}).items()}
    known = [table[x] for x in labels if x in table]
    reasons = []
    if known:
        level = max(known)
        reasons.append(f"labels {labels} give level {level}")
    else:
        level = cfg.get("default_level", 2)
        reasons.append(f"no known label, default level {level}")
    depth = cfg.get("module_depth", 2)
    tests = [g for s in cfg.get("suites", {}).values() for g in s.get("test_globs", [])]
    modules = {"/".join(f.split("/")[:depth]) for f in files if "/" in f and not hit(f, tests)}
    if len(modules) >= 3 and level < 2:
        level = 2
        reasons.append(f"touches {len(modules)} modules, raised to 2")
    level = path_floor(cfg, files, level, reasons)
    size = diff_size(mb)
    limit = cfg.get("size_limit_lines", 600)
    if size > limit and level < 3:
        level += 1
        reasons.append(f"diff is {size} lines (limit {limit}), raised one level")
    late = sorted(n for (_, n), r in ticket.items()
                  if r["verdict"] == "refuted" and r.get("after_coding"))
    if (late or a.refuted) and level < 3:
        level += 1
        reasons.append(f"assumption {late[0]} refuted after coding began (ledger), raised one level"
                       if late else
                       "an assumption was refuted after coding began, raised one level")
    if sens:
        level = 3
        reasons.append(touched)
    print_level(level, files, size, reasons, open_assumptions(ticket, level))


def open_assumptions(ticket, level):
    """A ticket's unknown assumptions; at level 3 also those only a sample supports."""
    kinds = ("unknown", "consistent-with-sample") if level == 3 else ("unknown",)
    return [{"n": n, "verdict": r["verdict"], "evidence": r.get("evidence", "")}
            for (_, n), r in sorted(ticket.items(), key=lambda kv: str(kv[0][1]))
            if r["verdict"] in kinds]


def print_level(level, files, size, reasons, open_items=()):
    print(json.dumps({"lane": branch(), "level": level, "review": REVIEW[level],
                      "max_rounds": ROUND_CAP[level],
                      "files_changed": len(files), "diff_lines": size, "reasons": reasons,
                      "open_assumptions": list(open_items)},
                     indent=2))


# ---------------------------------------------------------------- tests

def stem_of(path):
    name = pathlib.PurePosixPath(path).name
    return name.split(".")[0]


def cmd_tests(a):
    cfg = load_cfg()
    tier = a.tier
    files, _ = changed(a.base or cfg.get("base_branch", "main"))
    max_fraction = cfg.get("max_fraction", 0.4)
    max_files = cfg.get("max_files", 80)
    plan, notes = [], []
    tracked = [x.strip() for x in git("ls-files").splitlines() if x.strip()]
    for name, s in cfg.get("suites", {}).items():
        cwd = s.get("cwd", "").strip("/")
        strip = s.get("files_root", cwd).strip("/")

        def rel(f, c=strip):
            f = f[len(c) + 1:] if c and f.startswith(c + "/") else f
            return f'"{f}"' if re.search(r"[^A-Za-z0-9_./\-]", f) else f
        if tier == 3:
            plan.append({"suite": name, "scope": "full", "cwd": cwd, "commands": [s["full"]],
                         "why": "release candidate"})
            continue
        mine = [f for f in files if hit(f, s.get("paths", []))]
        always = [t for t in tracked if hit(t, s.get("always_run", []))] if tier >= 2 else []
        if not mine and not always:
            continue
        forced = [f for f in files if hit(f, cfg.get("forced_full", []))] + \
                 [f for f in mine if hit(f, s.get("forced_full", []))]
        if forced and tier >= 1:
            plan.append({"suite": name, "scope": "full", "cwd": cwd, "commands": [s["full"]],
                         "why": "forced full: " + ", ".join(sorted(set(forced))[:6])})
            continue
        globs = s.get("test_globs", [])
        all_tests = [t for t in tracked if hit(t, globs)]
        picked = {f for f in mine if hit(f, globs) and (root() / f).exists()}
        src = [f for f in mine if not hit(f, globs)
               and not f.lower().endswith((".md", ".txt", ".png", ".jpg", ".svg"))]
        unmapped = []
        for f in src:
            st = stem_of(f)
            found = set()
            if len(st) >= 4 and st.lower() not in GENERIC_STEMS:
                # "contains" suits CamelCase test names such as FooServiceEdgeCasesTest.php.
                rx = re.compile(re.escape(st) if s.get("match") == "contains" else
                                r"(^|[_.\-])" + re.escape(st) + r"([_.\-]|$)", re.I)
                found = {t for t in all_tests if rx.search(pathlib.PurePosixPath(t).name)}
            if found:
                picked |= found
            else:
                unmapped.append(f)
        picked |= set(always)
        # Never select a test file that names a production host.
        hosts = cfg.get("prod_hosts", [])
        if hosts:
            def names_prod(t):
                try:
                    body = (root() / t).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    return False
                return any(h in body for h in hosts)
            blocked = sorted(t for t in picked if names_prod(t))
            picked -= set(blocked)
            prod_all = [t for t in all_tests if names_prod(t)]
            if blocked:
                notes.append(f"{name}: left out {len(blocked)} selected test files that name a "
                             "production host: " + ", ".join(blocked[:5]))
            if prod_all:
                notes.append(f"{name}: {len(prod_all)} test files in this suite name a production "
                             "host. The full command must not run them. Check it before any full run.")
        related = s.get("related") if tier >= 1 else None
        too_many = all_tests and (len(picked) / len(all_tests) > max_fraction
                                  or len(picked) > max_files)
        if too_many and tier >= 1:
            plan.append({"suite": name, "scope": "full", "cwd": cwd, "commands": [s["full"]],
                         "why": f"selection is {len(picked)} of {len(all_tests)} test files"})
            continue
        cmds = []
        pre = s.get("file_prefix", "")
        if picked:
            cmds.append(s["focused"].replace(
                "{files}", " ".join(pre + rel(t) for t in sorted(picked))))
        if related and src:
            cmds.append(related.replace("{files}", " ".join(rel(f) for f in src)))
        entry = {"suite": name, "scope": "focused", "cwd": cwd, "commands": cmds,
                 "test_files": len(picked), "why": f"tier {tier}, {len(mine)} changed files"}
        if unmapped and not related:
            entry["unmapped"] = unmapped[:20]
            notes.append(f"{name}: {len(unmapped)} changed source files have no test matched by "
                         "name. Pick their tests by hand, or set this suite's 'related' command.")
        if cmds or unmapped:
            plan.append(entry)
    # {main} in a command is the main checkout, for tools a lane worktree has not installed.
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    main_dir = str(pathlib.Path(common).parent).replace("\\", "/") if common else str(root())
    for entry in plan:
        entry["commands"] = [c.replace("{main}", main_dir) for c in entry["commands"]]
    lint = [c for c in cfg.get("lint", [])] if tier <= 2 else cfg.get("lint_full", cfg.get("lint", []))
    print(json.dumps({"lane": branch(), "tier": tier, "changed_files": len(files),
                      "lint": lint, "plan": plan, "notes": notes}, indent=2))


# ---------------------------------------------------------------- run

WINDOWS = sys.platform == "win32"
# Seconds a timed-out POSIX process group gets between SIGTERM and SIGKILL.
KILL_GRACE = 5


def command_line(cmd):
    """One argument is a shell line, used as given. Several are quoted for the platform's shell:
    off Windows with shlex.join, so every character reaches the program literally; on Windows
    with list2cmdline, which leaves cmd.exe's |, &, <, > and ^ live in an unquoted argument."""
    if len(cmd) == 1:
        return cmd[0]
    return subprocess.list2cmdline(cmd) if WINDOWS else shlex.join(cmd)


def run_id(name, stamp):
    """A name a run's containers can carry. Docker and Compose both accept it."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")[:40] or "run"
    return f"lbo-{slug}-{stamp}"


def kill_tree(p):
    """Stop the command and everything it started."""
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        return
    # The command leads its own session (start_new_session), so its group holds every
    # descendant that did not leave it, including ones that ignore SIGTERM.
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.time() + KILL_GRACE
    while time.time() < deadline:
        p.poll()
        try:
            os.killpg(p.pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def remove_containers(rid):
    """Remove Docker containers a timed-out run left behind: those named after the run
    (exactly, or with a '-' or '_' suffix as Compose adds) or labelled lbo.run=<run id>.
    Returns (removed, problems); a container counts as removed only once Docker no longer
    lists it."""
    exe = shutil.which("docker")
    if not exe:
        return [], []

    def docker(*args):
        try:
            r = subprocess.run([exe, *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            return None, str(e)
        if r.returncode:
            return None, (r.stderr or r.stdout).strip()[:300] or f"exit {r.returncode}"
        return r.stdout, ""

    def ours():
        names, err = docker("ps", "-a", "--format", "{{.Names}}")
        if names is None:
            return None, err
        found = {n for n in names.split() if n == rid or n.startswith((rid + "-", rid + "_"))}
        labelled, err = docker("ps", "-a", "--filter", f"label=lbo.run={rid}",
                               "--format", "{{.Names}}")
        if labelled is None:
            return None, err
        return found | set(labelled.split()), ""

    found, err = ours()
    if found is None:
        return [], [f"could not list containers: {err}"]
    if not found:
        return [], []
    _, rm_err = docker("rm", "-f", *sorted(found))
    left, err = ours()
    if left is None:
        return [], [f"could not confirm removal of {', '.join(sorted(found))}: {err}"]
    problems = [f"still there: {', '.join(sorted(left & found))}" +
                (f" ({rm_err})" if rm_err else "")] if left & found else []
    return sorted(found - left), problems


def full_runs_today():
    today = now()[:10]
    return [r for r in read_rows("runs.jsonl")
            if r.get("scope") == "full" and str(r.get("at", ""))[:10] == today]


def cmd_run(a):
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not cmd:
        sys.exit("lbo: give the command after --")
    reason = (a.reason or "").strip()
    if a.reason is not None and not reason:
        sys.exit("lbo: --reason needs some text")
    if a.scope == "full" and not a.expect_fail and not reason:
        done = len(full_runs_today())
        if done:
            sys.exit(f'lbo: a full run has already been made today ({done}). A project runs one full '
                     'suite per release, at most once a day, on its own machine; lanes run only the '
                     'tests for what they touched. Add --reason "<why another full run>" to run one more.')
    line = command_line(cmd)
    logs = lbo_dir() / "runs"
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    log = logs / f"{re.sub(r'[^A-Za-z0-9_.-]', '-', a.name)}-{stamp}.log"
    cwd = str(root() / a.cwd) if a.cwd else str(root())
    rid = run_id(a.name, f"{stamp}-{os.getpid()}")
    env = dict(os.environ, LBO_RUN_ID=rid)
    t0 = time.time()
    code = None
    removed, problems = [], []
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        p = subprocess.Popen(line, shell=True, cwd=cwd, env=env, stdout=fh,
                             stderr=subprocess.STDOUT, start_new_session=not WINDOWS)
        try:
            code = p.wait(timeout=a.timeout * 60 if a.timeout else None)
        except subprocess.TimeoutExpired:
            kill_tree(p)
            try:
                p.wait(timeout=KILL_GRACE + 30)
            except subprocess.TimeoutExpired:
                p.kill()
            removed, problems = remove_containers(rid)
            code = 124
    secs = round(time.time() - t0, 1)
    # --expect-fail is for proving a test fails without its fix: failing is the good outcome.
    good = (code not in (0, 124)) if a.expect_fail else (code == 0)
    append("runs.jsonl", {"at": now(), "name": a.name, "lane": branch(), "tier": a.tier,
                          "scope": "proof" if a.expect_fail else a.scope, "seconds": secs,
                          "exit": code, "ok": good, "cmd": line[:500], "run_id": rid,
                          "log": str(log.relative_to(root())).replace("\\", "/"),
                          **({"reason": reason} if reason else {})})
    tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-a.tail:]
    print("\n".join(tail))
    if removed:
        print(f"[lbo] removed containers left by the run: {', '.join(removed)}")
    for problem in problems:
        print(f"[lbo] WARNING: container cleanup failed, {problem}. Remove them by hand.")
    if code == 124:
        state = "TIMED OUT"
    elif a.expect_fail:
        state = ("FAILED AS EXPECTED, the test catches the bug" if good else
                 "PASSED BUT A FAILURE WAS EXPECTED: the test is vacuous, rewrite it")
    else:
        state = "PASSED" if good else f"FAILED (exit {code})"
    print(f"\n[lbo] {a.name}: {state} in {secs}s. Full log: {log}")
    sys.exit(0 if good else 1)


# ---------------------------------------------------------------- findings

def norm(value, allowed, default):
    v = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    return v if v in allowed else default


TEXT_CAP = 2000
VERDICTS = ["impressed", "not-yet", "annoyed"]
# A path:line reference inside a finding's detail counts as evidence.
PATH_LINE = re.compile(r"[\w./\\-]+\.\w+:\d+")
FILE_LINE = re.compile(r"^(.*?):(\d+)(?:[-:]\d+)*$")


def split_file_line(item):
    """(file, line) from an item's file and line fields; a file such as 'a.py:12' is split.
    line is an int or None."""
    file = str(item.get("file") or "").strip()
    line = item.get("line")
    if isinstance(line, bool) or not isinstance(line, (int, str)):
        line = None
    else:
        try:
            line = int(str(line).strip())
        except ValueError:
            line = None
    m = FILE_LINE.match(file)
    if m and m.group(1):
        file = m.group(1)
        if line is None:
            line = int(m.group(2))
    return file, (line if line is not None and line > 0 else None)


def finding_row(lane, rnd, reviewer, item, level=None):
    title = str(item.get("title") or item.get("claim") or item.get("summary") or "").strip()
    fid = hashlib.sha1(f"{lane}|{rnd}|{reviewer}|{title}".encode("utf-8")).hexdigest()[:8]
    file, line = split_file_line(item)
    detail = str(item.get("detail") or "").strip()[:TEXT_CAP]
    row = {"type": "finding", "id": fid, "at": now(), "lane": lane, "round": rnd,
           "reviewer": reviewer, "severity": norm(item.get("severity"), SEVERITIES, "medium"),
           "class": norm(item.get("class"), CLASSES, "unclassified"),
           "file": file, "title": title[:300], "detail": detail,
           "fix": str(item.get("fix") or "").strip()[:TEXT_CAP],
           "supported": bool((file and line) or PATH_LINE.search(detail))}
    if line:
        row["line"] = line
    if level is not None:
        row["level"] = level
    return row


def check_round_cap(a):
    cap = ROUND_CAP[a.level] if a.level is not None else MAX_ROUND_CAP
    if a.round > cap and not a.over_cap:
        sys.exit(f"lbo: round {a.round} is over the cap of {cap} for "
                 f"{'level ' + str(a.level) if a.level is not None else 'any level'}. Open critical or high "
                 "findings or a live exposure go to Jason; medium and low become follow-up tickets. "
                 'To log it anyway add --over-cap "<who approved it>".')


def cmd_finding(a):
    lane = getattr(a, "lane", None) or branch()
    level = getattr(a, "level", None)
    if a.action in ("import", "add"):
        check_round_cap(a)
    if a.action == "import":
        data = json.loads(pathlib.Path(a.file).read_text(encoding="utf-8", errors="replace"))
        items = data.get("findings", []) if isinstance(data, dict) else data
        rows = [finding_row(lane, a.round, a.reviewer, i, level) for i in items
                if isinstance(i, dict)]
        for r in rows:
            append("findings.jsonl", r)
        if not rows:
            clean = {"type": "clean-round", "at": now(), "lane": lane,
                     "round": a.round, "reviewer": a.reviewer}
            if level is not None:
                clean["level"] = level
            append("findings.jsonl", clean)
        if isinstance(data, dict) and "verdict" in data:
            verdict = {"type": "verdict", "lane": lane, "round": a.round, "reviewer": a.reviewer,
                       "level": level, "verdict": norm(data.get("verdict"), VERDICTS, "unrecorded"),
                       "why": str(data.get("why") or "").strip()[:500], "at": now()}
            append("findings.jsonl", verdict)
        print(f"[lbo] logged {len(rows)} findings for {lane} round {a.round} ({a.reviewer})")
        for r in rows:
            print(f"  {r['id']}  {r['severity']:<8} {r['class']:<12} {r['title'][:90]}")
    elif a.action == "add":
        r = finding_row(lane, a.round, a.reviewer,
                        {"title": a.title, "severity": a.severity, "class": a.cls,
                         "file": a.file, "line": a.line}, level)
        append("findings.jsonl", r)
        print(f"[lbo] logged {r['id']}")
    elif a.action == "dispose":
        row = {"type": "disposition", "id": a.id, "at": now(), "real": a.real,
               "became": a.became, "note": a.note or ""}
        if a.cls:
            row["class"] = norm(a.cls, CLASSES, "unclassified")
        if a.severity:
            row["severity"] = a.severity
        append("findings.jsonl", row)
        print(f"[lbo] recorded disposition for {a.id}")


def cmd_escape(a):
    append("findings.jsonl", {"type": "escape", "at": now(), "lane": branch(), "test": a.test,
                              "reason": a.reason})
    print("[lbo] escape logged. Add the path to forced_full or the test to always_run.")


# ---------------------------------------------------------------- assumptions

ASSUME_VERDICTS = ["verified", "refuted", "unknown", "consistent-with-sample"]


def stamp(row):
    """A row's time as an aware datetime. merge=union can put an older row after a newer one,
    so 'latest' is decided by this, with file order as the tie-break. No time sorts first."""
    try:
        t = datetime.datetime.fromisoformat(str(row.get("at", "")))
        return t.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)


def latest_assumptions(rows, ticket=None):
    """The newest row for each (ticket, assumption number). A row without a ticket, a usable
    number or a known verdict is not recorded: it is skipped with a warning."""
    best, skipped = {}, 0
    for idx, r in enumerate(rows):
        if r.get("type") != "assumption":
            continue
        n = assume_n(r.get("n"))
        if not isinstance(r.get("ticket"), str) or n is None or r.get("verdict") not in ASSUME_VERDICTS:
            skipped += 1
            continue
        if ticket is not None and r["ticket"] != ticket:
            continue
        key = (r["ticket"], n)
        rank = (stamp(r), idx)
        if key not in best or rank >= best[key][0]:
            best[key] = (rank, dict(r, n=n))
    if skipped:
        print(f"[lbo] WARNING: {skipped} malformed assumption rows in findings.jsonl ignored",
              file=sys.stderr)
    return {k: v[1] for k, v in best.items()}


def assume_n(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def cmd_assume(a):
    if a.action == "import":
        data = json.loads(pathlib.Path(a.file).read_text(encoding="utf-8", errors="replace"))
        items = data.get("assumptions", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            sys.exit("lbo: expected a JSON array of {n, verdict, evidence}")
        lane = a.lane or branch()
        rows = []
        for i, item in enumerate(items, 1):
            n = assume_n(item.get("n")) if isinstance(item, dict) else None
            if n is None:
                print(f"[lbo] WARNING: item {i} has no usable \"n\", skipped", file=sys.stderr)
                continue
            raw = str(item.get("verdict") or "").strip()
            verdict = norm(raw, ASSUME_VERDICTS, "unknown")
            if verdict == "unknown" and raw.lower() != "unknown":
                print(f"[lbo] WARNING: assumption {n} has verdict {raw!r}, stored as unknown",
                      file=sys.stderr)
            rows.append({"type": "assumption", "ticket": a.ticket, "lane": lane, "n": n,
                         "verdict": verdict,
                         "evidence": str(item.get("evidence") or "").strip()[:TEXT_CAP],
                         "checker": a.checker, "after_coding": bool(a.after_coding), "at": now()})
        for r in rows:
            append("findings.jsonl", r)
        print(f"[lbo] logged {len(rows)} assumptions for {a.ticket} ({a.checker}"
              f"{', after coding began' if a.after_coding else ''})")
        for v in ASSUME_VERDICTS:
            print(f"  {v:<22} {sum(r['verdict'] == v for r in rows):>3}")
        for v in ("refuted", "unknown", "consistent-with-sample"):
            for r in rows:
                if r["verdict"] == v:
                    print(f"  [{v}] {r['n']}: {r['evidence'] or '(no evidence given)'}")
    elif a.action == "list":
        latest = latest_assumptions(read_rows("findings.jsonl"), a.ticket)
        if not latest:
            print("No assumptions recorded" + (f" for {a.ticket}." if a.ticket else "."))
        for (t, n), r in sorted(latest.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
            tags = [r.get("checker") or "?"] + (["after coding began"] if r.get("after_coding") else [])
            print(f"{t}  #{n}  {r['verdict']}  ({', '.join(tags)})  {r.get('evidence', '')[:160]}")


# ---------------------------------------------------------------- invariants

LIST_ITEM = re.compile(r"^\s*(?:[-*]|\d+\.)\s")
TOKEN = re.compile(r"""[^\s`'"\[\]<>,;|]+""")
QUOTED = re.compile(r"""`([^`]+)`|"([^"]+)"|'([^']+)'""")
REF_SUFFIX = re.compile(r"(?:::[^:/\\]*|:\d+)+$")


def invariant_paths(line):
    """Path-like tokens in a line: they hold a slash or backslash and end in a file extension,
    once a trailing ::name or :line is taken off."""
    cands = []
    for tok in TOKEN.findall(line):
        tok = tok.strip("*").rstrip(".:")
        # A parenthesis may belong to the path (web/src/(app)/page.ts) or wrap it: try both.
        cands += [tok, tok.lstrip("(").rstrip(")")]
    # Quoted spans keep spaces inside a path.
    cands += [next(g for g in m if g) for m in QUOTED.findall(line)]
    out = []
    for tok in cands:
        tok = REF_SUFFIX.sub("", tok.strip().rstrip(".:"))
        last = re.split(r"[\\/]", tok)[-1]
        if ("/" in tok or "\\" in tok) and re.search(r"\.\w+$", last) and tok not in out:
            out.append(tok)
    return out


def path_exists_in_repo(rel):
    base = root().resolve()
    try:
        target = (base / rel.replace("\\", "/")).resolve()
        return target.is_file() and (target == base or base in target.parents)
    except OSError:
        return False


def cmd_invariants(a):
    p = lbo_dir() / "invariants.md"
    if not p.exists():
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()
        alt = pathlib.Path(common).parent / ".lbo" / "invariants.md" if common else None
        p = alt if alt and alt.exists() else None
    if p is None:
        print("No .lbo/invariants.md: nothing to check.")
        return
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    items = [(i, ln) for i, ln in enumerate(lines, 1) if LIST_ITEM.match(ln)]
    bad = []
    for i, ln in items:
        paths = invariant_paths(ln)
        if not any(path_exists_in_repo(x) for x in paths):
            bad.append((i, ln.strip(), paths))
    for i, ln, paths in bad:
        why = ("none of " + ", ".join(paths) + " exists") if paths else "no test file path named"
        print(f"  line {i}: {why}: {ln[:120]}")
    print(f"{len(items)} invariant lines checked, {len(bad)} without an existing test file.")
    if bad:
        sys.exit(1)


# ---------------------------------------------------------------- worktrees

def dir_size(path):
    total = 0
    stack = [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def cmd_worktrees(a):
    """List lane worktrees and say which are safe to remove. Removes only with --remove."""
    entries, cur = [], {}
    for line in git("worktree", "list", "--porcelain").splitlines() + [""]:
        if not line.strip():
            if cur:
                entries.append(cur)
            cur = {}
        else:
            k, _, v = line.partition(" ")
            cur[k] = v or True
    if not entries:
        sys.exit("lbo: no worktrees found")
    main_path = entries[0]["worktree"]
    here = str(root()).replace("\\", "/").lower()
    try:
        base_cfg = load_cfg().get("base_branch", "main")
    except SystemExit:
        base_cfg = "main"
    bases = [b for b in dict.fromkeys([a.base, base_cfg, "origin/" + base_cfg, "main",
                                       "origin/main", "master", "origin/master"])
             if b and sh(["git", "rev-parse", "--verify", "-q", b], cwd=root())[0] == 0]
    rows = []
    for e in entries[1:]:
        path = e["worktree"]
        name = pathlib.PurePosixPath(path.replace("\\", "/")).name
        br = str(e.get("branch", "")).replace("refs/heads/", "") or "(detached)"
        head = e.get("HEAD", "")
        why = []
        if not pathlib.Path(path).exists():
            rows.append({"name": name, "path": path, "branch": br, "ok": False, "gone": True,
                         "why": ["folder is missing; 'git worktree prune' clears the record"]})
            continue
        if path.replace("\\", "/").lower() == here:
            why.append("you are in it")
        if e.get("locked"):
            why.append("locked")
        code, out = sh(["git", "status", "--porcelain"], cwd=path)
        dirty = [x for x in out.splitlines() if x.strip()]
        if code or dirty:
            why.append(f"{len(dirty)} uncommitted or untracked files")
        merged = next((b for b in bases if sh(["git", "merge-base", "--is-ancestor", head, b],
                                              cwd=root())[0] == 0), None)
        if not merged:
            pushed = git("branch", "-r", "--contains", head).strip()
            why.append("not merged into " + "/".join(bases[:2]) +
                       ("" if pushed else ", and not pushed anywhere"))
        days = None
        ts = git("log", "-1", "--format=%ct", head).strip()
        if ts.isdigit():
            days = int((time.time() - int(ts)) / 86400)
        if a.days and days is not None and days < a.days:
            why.append(f"last commit {days} days ago (under --days {a.days})")
        rows.append({"name": name, "path": path, "branch": br, "days": days, "ok": not why,
                     "why": why, "merged": merged})
    if a.sizes:
        for r in rows:
            if not r.get("gone"):
                r["mb"] = dir_size(r["path"]) // (1024 * 1024)
    ok = [r for r in rows if r["ok"]]
    print(f"Main checkout: {main_path}")
    print(f"{len(rows)} worktrees: {len(ok)} safe to remove, {len(rows) - len(ok)} kept\n")
    for title, group in (("SAFE TO REMOVE (merged, clean)", ok),
                         ("KEPT", [r for r in rows if not r["ok"]])):
        if group:
            print(title)
        for r in sorted(group, key=lambda x: -(x.get("mb") or 0)):
            size = f"{r['mb']:>7} MB  " if "mb" in r else ""
            age = f"{r['days']}d" if r.get("days") is not None else "?"
            print(f"  {size}{r['name']:<28} {r['branch']:<34} {age:>5}  " + "; ".join(r["why"]))
        if group:
            print()
    if a.sizes:
        print(f"Space in safe-to-remove worktrees: {sum(r.get('mb', 0) for r in ok) / 1024:.1f} GB "
              f"of {sum(r.get('mb', 0) for r in rows) / 1024:.1f} GB in all worktrees")
    if not a.remove:
        print("Nothing was removed. Add --remove to remove the safe ones.")
        return
    done = failed = 0
    for r in ok:
        code, out = sh(["git", "worktree", "remove", r["path"]], cwd=root())
        if code:
            failed += 1
            print(f"  could not remove {r['name']} (left as it is)")
            continue
        done += 1
        if r["branch"] != "(detached)":
            sh(["git", "branch", "-d", r["branch"]], cwd=root())
    sh(["git", "worktree", "prune"], cwd=root())
    print(f"Removed {done} worktrees, {failed} failed. Merged branches were deleted locally; "
          "unmerged ones were never touched.")


# ---------------------------------------------------------------- report

def escape_min_full_runs():
    try:
        return int(load_cfg().get("escape_min_full_runs", 5))
    except (SystemExit, TypeError, ValueError):
        return 5


def level_name(v):
    return str(v) if isinstance(v, int) and not isinstance(v, bool) else "unknown"


def level_sort(v):
    return (1, 0) if level_name(v) == "unknown" else (0, v)


def as_round(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def report_evidence(rows, finds):
    """Sections that show how well the findings are backed, and who is compared with whom."""
    reviewers = sorted({f.get("reviewer", "?") for f in finds.values()})
    print("\n## Evidence\n")
    print("Evidence by reviewer (findings with a file and line, or a path:line in the detail):")
    print(f"  {'reviewer':<10} {'supported':>9} {'unsupported':>11} {'not recorded':>12}")
    for rv in reviewers:
        fs = [f for f in finds.values() if f.get("reviewer", "?") == rv]
        yes = sum(f.get("supported") is True for f in fs)
        no = sum(f.get("supported") is False for f in fs)
        print(f"  {rv:<10} {yes:>9} {no:>11} {len(fs) - yes - no:>12}")
    cells = {}
    for f in finds.values():
        key = (f.get("level"), as_round(f.get("round")), f.get("reviewer", "?"))
        c = cells.setdefault(key, [0, 0, 0])
        c[0] += 1
        c[1] += f.get("severity") in ("high", "critical")
        c[2] += f.get("real") == "no"
    for r in rows:
        if r.get("type") == "clean-round":
            cells.setdefault((r.get("level"), as_round(r.get("round")),
                              r.get("reviewer", "?")), [0, 0, 0])
    print("\nBy reviewer and level (compare reviewers only within the same level and round;"
          " high or critical uses the corrected severity):")
    print(f"  {'level':<8} {'round':>5}  {'reviewer':<10} {'findings':>8} {'high/crit':>9} {'not real':>8}")
    for (lv, rnd, rv), c in sorted(cells.items(), key=lambda kv: (level_sort(kv[0][0]),
                                                                  kv[0][1], kv[0][2])):
        print(f"  {level_name(lv):<8} {rnd:>5}  {rv:<10} {c[0]:>8} {c[1]:>9} {c[2]:>8}")
    order = {s: i for i, s in enumerate(SEVERITIES)}
    print("\nSeverity corrections by reviewer (raised / lowered after checking):")
    for rv in reviewers:
        fs = [f for f in finds.values() if f.get("reviewer", "?") == rv
              and f.get("severity_reported") in order and f.get("severity") in order]
        raised = sum(order[f["severity"]] < order[f["severity_reported"]] for f in fs)
        lowered = sum(order[f["severity"]] > order[f["severity_reported"]] for f in fs)
        print(f"  {rv:<10} raised {raised}, lowered {lowered}")
    verdicts = [r for r in rows if r.get("type") == "verdict"]
    print("\nVerdicts by reviewer:")
    if not verdicts:
        print("  none recorded")
    for rv in sorted({r.get("reviewer", "?") for r in verdicts}):
        vs = [r.get("verdict") for r in verdicts if r.get("reviewer", "?") == rv]
        line = ", ".join(f"{v.replace('-', ' ')} {vs.count(v)}" for v in VERDICTS)
        if vs.count("unrecorded"):
            line += f", unrecorded {vs.count('unrecorded')}"
        print(f"  {rv:<10} {line}")


def report_assumptions(rows):
    latest = latest_assumptions(rows)
    print(f"\n## Assumptions ({len(latest)} checked, latest verdict per ticket and number)\n")
    if not latest:
        print("  none recorded")
        return
    counts = {v: sum(r["verdict"] == v for r in latest.values()) for v in ASSUME_VERDICTS}
    for v in ASSUME_VERDICTS:
        print(f"  {v:<22} {counts[v]:>4}")
    bad = counts["refuted"] + counts["unknown"]
    print(f"Refuted or unknown: {bad} of {len(latest)} ({100 * bad / len(latest):.0f}%)")
    late = sum(r["verdict"] == "refuted" and r.get("after_coding") for r in latest.values())
    print(f"Refuted after coding began: {late}")


def cmd_report(a):
    rows = read_rows("findings.jsonl")
    finds = {r["id"]: dict(r, severity_reported=r.get("severity")) for r in rows
             if r.get("type") == "finding"}
    # The newest disposition wins, by time, since merge=union does not keep file order.
    for _, r in sorted(enumerate(rows), key=lambda ir: (stamp(ir[1]), ir[0])):
        if r.get("type") == "disposition" and r.get("id") in finds:
            finds[r["id"]].update({k: v for k, v in r.items() if k in ("real", "became", "class")})
            if r.get("severity") in SEVERITIES:
                finds[r["id"]]["severity"] = r["severity"]
    rounds = {}
    for r in rows:
        if r.get("type") in ("finding", "clean-round"):
            rounds[r["lane"]] = max(rounds.get(r["lane"], 0), int(r.get("round") or 0))
    print(f"# lbo report, {now()}\n")
    print(f"## Review ({len(finds)} findings, {len(rounds)} lanes)\n")
    if rounds:
        vals = sorted(rounds.values())
        print(f"Rounds per lane: median {vals[len(vals) // 2]}, max {vals[-1]}, "
              f"lanes at 9+: {sum(v >= 9 for v in vals)}")
        for lane, n in sorted(rounds.items(), key=lambda x: -x[1])[:15]:
            print(f"  {n:>3}  {lane}")
    total = len(finds) or 1
    print("\nBy class:")
    for c in CLASSES:
        n = sum(f["class"] == c for f in finds.values())
        if n:
            print(f"  {c:<13} {n:>4}  {100 * n / total:.0f}%")
    print("\nBy reviewer (findings / high or critical / recorded as not real):")
    for rv in sorted({f["reviewer"] for f in finds.values()}):
        fs = [f for f in finds.values() if f["reviewer"] == rv]
        print(f"  {rv:<10} {len(fs):>4} / {sum(f['severity'] in ('high', 'critical') for f in fs):>3}"
              f" / {sum(f.get('real') == 'no' for f in fs):>3}")
    undisposed = sum("real" not in f for f in finds.values())
    print(f"\nFindings with no recorded disposition: {undisposed}")
    became = {}
    for f in finds.values():
        if f.get("became"):
            became[f["became"]] = became.get(f["became"], 0) + 1
    if became:
        print("Became: " + ", ".join(f"{k} {v}" for k, v in sorted(became.items())))
    escapes = [r for r in rows if r.get("type") == "escape"]
    runs = read_rows("runs.jsonl")
    full_runs = sum(1 for r in runs if r.get("scope") == "full")
    print(f"Test selection escapes: {len(escapes)} over {full_runs} full runs")
    min_full = escape_min_full_runs()
    if full_runs < min_full:
        print(f"Test selection is not yet tested: fewer than {min_full} full runs recorded.")
    report_evidence(rows, finds)
    print(f"\n## Test runs ({len(runs)})\n")
    for scope in ("full", "focused", "proof", "other"):
        rs = [r for r in runs if (r.get("scope") or "other") == scope]
        if rs:
            hrs = sum(r.get("seconds") or 0 for r in rs) / 3600
            bad = sum(1 for r in rs if not r.get("ok", r.get("exit") == 0))
            what = "passed when they should have failed" if scope == "proof" else "failed or timed out"
            print(f"  {scope:<8} {len(rs):>4} runs  {hrs:6.1f} h  {bad} {what}")
    lanes = {}
    for r in runs:
        if r.get("scope") == "full":
            lanes.setdefault(r.get("lane") or "unknown", []).append(r)
    if lanes:
        print("\nFull runs per lane (reasons given for runs beyond one a day):")
        for lane, rs in sorted(lanes.items()):
            reasons = "; ".join(r["reason"] for r in rs if r.get("reason"))
            print(f"  {len(rs):>3}  {lane}" + (f"  [{reasons}]" if reasons else ""))
    report_assumptions(rows)


# ---------------------------------------------------------------- cli

def main():
    # Windows consoles default to cp1252; test output often carries other characters.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="lbo", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)

    p = sub.add_parser("level")
    p.add_argument("--labels", default="")
    p.add_argument("--base")
    p.add_argument("--refuted", action="store_true",
                   help="an assumption was refuted after coding began")
    p.add_argument("--ticket", help="read this ticket's assumption verdicts from the ledger")
    p.set_defaults(fn=cmd_level)

    p = sub.add_parser("tests")
    p.add_argument("--tier", type=int, choices=[0, 1, 2, 3], required=True)
    p.add_argument("--base")
    p.set_defaults(fn=cmd_tests)

    p = sub.add_parser("run")
    p.add_argument("--name", required=True)
    p.add_argument("--tier", type=int)
    p.add_argument("--scope", choices=["full", "focused", "other"], default="other")
    p.add_argument("--cwd", help="folder relative to the repo root")
    p.add_argument("--timeout", type=float, help="minutes")
    p.add_argument("--reason", help="why a second full run is needed today")
    p.add_argument("--tail", type=int, default=40)
    p.add_argument("--expect-fail", action="store_true",
                   help="a proof run: the command is meant to fail (test without its fix)")
    p.add_argument("cmd", nargs=argparse.REMAINDER)
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("finding")
    fs = p.add_subparsers(dest="action", required=True)
    q = fs.add_parser("import")
    q.add_argument("file")
    q.add_argument("--round", type=int, required=True)
    q.add_argument("--reviewer", required=True)
    q.add_argument("--lane")
    q.add_argument("--level", type=int, choices=sorted(ROUND_CAP), help="the lane's level, to apply its round cap")
    q.add_argument("--over-cap", help="who approved a round past the cap")
    q = fs.add_parser("add")
    q.add_argument("--round", type=int, required=True)
    q.add_argument("--level", type=int, choices=sorted(ROUND_CAP))
    q.add_argument("--over-cap")
    q.add_argument("--reviewer", required=True)
    q.add_argument("--severity", choices=SEVERITIES, required=True)
    q.add_argument("--class", dest="cls", choices=CLASSES, default="unclassified")
    q.add_argument("--file", default="")
    q.add_argument("--line", type=int, help="line number in --file")
    q.add_argument("--title", required=True)
    q.add_argument("--lane")
    q = fs.add_parser("dispose")
    q.add_argument("--id", required=True)
    q.add_argument("--real", choices=["yes", "no"], required=True)
    q.add_argument("--became", choices=["fix", "rule", "test", "invariant", "declined"],
                   default="fix")
    q.add_argument("--class", dest="cls", choices=CLASSES)
    q.add_argument("--severity", choices=SEVERITIES,
                   help="the severity after you checked it, when it differs from the reviewer's")
    q.add_argument("--note")
    p.set_defaults(fn=cmd_finding)

    p = sub.add_parser("assume")
    asub = p.add_subparsers(dest="action", required=True)
    q = asub.add_parser("import")
    q.add_argument("file")
    q.add_argument("--ticket", required=True)
    q.add_argument("--lane")
    q.add_argument("--checker", default="codex")
    q.add_argument("--after-coding", action="store_true",
                   help="the check was made after coding began")
    q = asub.add_parser("list")
    q.add_argument("--ticket")
    p.set_defaults(fn=cmd_assume)

    p = sub.add_parser("invariants")
    isub = p.add_subparsers(dest="action", required=True)
    isub.add_parser("check")
    p.set_defaults(fn=cmd_invariants)

    p = sub.add_parser("escape")
    p.add_argument("--test", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(fn=cmd_escape)

    sub.add_parser("report").set_defaults(fn=cmd_report)

    p = sub.add_parser("worktrees")
    p.add_argument("--base", help="extra branch to count as 'merged into'")
    p.add_argument("--sizes", action="store_true", help="measure each folder (slow)")
    p.add_argument("--days", type=int, help="keep worktrees whose last commit is newer than this")
    p.add_argument("--remove", action="store_true", help="remove the ones listed as safe")
    p.set_defaults(fn=cmd_worktrees)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
