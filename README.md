# lean-build

A Claude Code skill and a small helper script for running multi-ticket software builds with AI agents: fewer review rounds, less time spent on tests, and a record of what each build cost.

It is a process (`SKILL.md`) plus a tool (`scripts/lbo.py`) that takes the judgment calls an orchestrating agent tends to get wrong and makes them mechanical:

- how much review a change needs;
- which tests to run for a given diff;
- waiting for a test run without polling its log;
- recording every review finding and what happened to it;
- clearing out finished git worktrees.

The script is plain Python with no dependencies. It works on Windows, macOS and Linux.

**Websites are the exception.** A public-facing website with no dashboard, sign-in or app side is kept simple: make it work and check it in the browser. It gets no Codex review rounds and no end pass unless the owner asks for them. Apps are built for the long run: maintainable, secure, well built and ready for future developers, with the full process. A website that gains a dashboard, sign-in or app side counts as an app. Declare a website with `"kind": "website"` in `.lbo/config.json`. A website may still name a risky file in `min_level_paths`; a change to that file gets the level written there.

## Why it exists

The process was shaped by measuring about three weeks of AI-driven work on each of two production codebases. The short version (details in [docs/baseline.md](docs/baseline.md)):

- **84 to 86% of adversarial review findings were semantic**: races, lock order, tenant scoping, state, migrations. Lint-catchable findings were 4 to 8%. Better linting does not replace review.
- **A quarter to a third of lanes needed nine or more review rounds.** That tail is the main cost of review. Waiting on the reviewer was 2 to 11% of agent time.
- **Tests took 20 to 24% of agent time**, mostly in focused runs, log polling and queueing behind shared resources, not in the full suite.

So the process puts its effort into the ticket and the design before coding, into asking the reviewer for a design when findings repeat, and into running fewer and better-chosen tests.

## Install

The repository root is the skill folder. Clone it into your Claude Code skills directory:

```bash
git clone <this repo's URL> "$HOME/.claude/skills/lean-build"
```

The same line works in bash on Linux and macOS and in PowerShell on Windows, where the folder is `%USERPROFILE%\.claude\skills\lean-build`. Write `$HOME`, not `~`: Windows PowerShell 5.1 passes `~` to native programs unexpanded.

Requirements: Python 3.9 or newer, and git.

## Set up a project

From inside the project's git checkout:

```bash
python "$HOME/.claude/skills/lean-build/scripts/lbo.py" init
```

(On Linux the interpreter may be `python3`.)

This creates a `.lbo/` folder with a `config.json` to fill in. The config describes your test suites and how to run them, which paths are sensitive, which tests always run, and which hostnames are production. See [docs/config.md](docs/config.md).

**Fill in `prod_hosts` and read every `full` command before the first full run.** See "Safety" below.

Commit `.lbo/` (the config, `invariants.md`, `findings.jsonl` and `runs.jsonl`). Run logs under `.lbo/runs/` are ignored. Lane worktrees without their own config read the main checkout's copy.

Then ask Claude Code to run the build with the lean-build skill.

## Commands

Run from anywhere inside a project checkout or worktree. `LBO` is `python <skill folder>/scripts/lbo.py`.

| Command | What it does |
| --- | --- |
| `LBO init` | Create `.lbo/` with a config template |
| `LBO level --labels ui,bounded` | Review level (0 to 3) for the current diff, with the reasons |
| `LBO tests --tier 1` | The test commands to run for the current diff at a tier (0 to 3) |
| `LBO run --name N --scope focused --tier 1 [--timeout MIN] -- CMD` | Run CMD to completion, log it, print the tail, record the time |
| `LBO run --scope full --reason "WHY" ...` | One full run per project per day (one per release); a second the same day is refused unless `--reason` is given, and the reason is recorded and shown by `LBO report` |
| `LBO run --expect-fail ...` | A proof run: the command is meant to fail (a test without its fix) |
| `LBO finding import FILE --round 2 --reviewer codex --level 3` | Log a reviewer's findings from JSON (detail, fix, line, whether each is supported by a file and line, the level, and the reply's verdict); refused past the level's round cap unless `--over-cap "who"` |
| `LBO finding add ... --line N` | Log one finding by hand |
| `LBO finding dispose --id ID --real no --became declined [--severity S]` | Record what happened to a finding, and its corrected severity |
| `LBO assume import FILE --ticket KEY [--lane L] [--checker NAME] [--after-coding]` | Log the assumption check's verdicts (verified, refuted, unknown, consistent-with-sample) |
| `LBO assume list [--ticket KEY]` | The latest verdict per ticket and assumption |
| `LBO level --labels L --ticket KEY` | Also reads the ticket's assumptions: refuted after coding began raises one level, and `open_assumptions` lists what is unproven |
| `LBO invariants check` | Every list line in `.lbo/invariants.md` must name a test file that exists; exit 1 if not |
| `LBO escape --test T --reason R` | Log a test the selection wrongly skipped |
| `LBO report` | Rounds per lane, findings by class, wrong findings per reviewer, evidence by reviewer, reviewers compared per level and round, severity corrections, verdicts, escapes against full runs, assumption counts, test hours |
| `LBO worktrees [--sizes] [--remove]` | List lane worktrees that are merged and clean, and optionally remove them |

### Review levels

| Level | Applies to | Review |
| --- | --- | --- |
| 0 | Wording, screen-only, copy, layout, config, small items | Tests and a browser check, no AI review |
| 1 | Isolated UI, bounded single-module changes | One round |
| 2 | Standard backend work, three or more modules | One round |
| 3 | Security, money, migrations (auth, tenant isolation, concurrency, deletion) | At most two rounds: Codex, then the second-vendor end pass |

After the cap, open critical or high findings or a live exposure go to the owner; medium and low become follow-up tickets. Tickets are at most 3 points; each epic has a budget (default 2 weeks, about 40 points), a 25% growth tripwire and a release every 1 to 3 days. See SKILL.md section 0.

The level starts from the ticket's labels. The diff can only raise it: sensitive paths force level 3, and a large diff or a refuted assumption adds one. A project declared as a website (`"kind": "website"`) is level 0, except when a changed file matches its `min_level_paths`.

### Test tiers

| Tier | When | What runs |
| --- | --- | --- |
| 0 | Inside a coding agent's loop | Lint on changed files and the tests matched to them |
| 1 | A lane is ready for review | The same over the whole lane diff |
| 2 | Lanes merged onto the integration branch | The same against the base branch, plus the always-run list |
| 3 | Release candidate | Every suite in full, once |

Tests are matched to changed source files by file name, unless a suite configures a "related tests" command (for example `vitest related`). Files it cannot match are listed as unmapped for the agent to handle. Changes to configured paths (fixtures, lockfiles, shared setup) return the full suite.

## Safety

- **A "full" test command is dangerous until you have read it.** On first use of this tool, a bare end-to-end "run everything" command executed specs that were hard-coded to a production site. List production hostnames in `prod_hosts`: the script then refuses to select any test file that names one and warns before a full run. Make each `full` command name the folders it may run.
- `LBO run --timeout` stops the whole command on a timeout: the process tree on Windows (`taskkill /T`), the process group on Linux and macOS (SIGTERM, then SIGKILL after 5 seconds, so children that ignore SIGTERM go too). It also removes Docker containers named after the run: the command gets `LBO_RUN_ID` in its environment, and a container named `$LBO_RUN_ID`, `$LBO_RUN_ID-<suffix>` or `$LBO_RUN_ID_<suffix>` (a Compose project of that name), or labelled `lbo.run=$LBO_RUN_ID`, is removed with `docker rm -f`.
- A single argument after `--` is a shell line and is run as given. With several, on Linux and macOS each reaches the program as written (`shlex.join`). On Windows they are joined with `list2cmdline` and run by `cmd.exe`, which still reads `|`, `&`, `<`, `>` and `^` in an unquoted argument.
- `LBO worktrees --remove` only removes worktrees that are merged into the base branch and have no uncommitted or untracked files. It never forces.
- The script never pushes, merges, deploys or calls a network service. It reads git, runs the commands you configure, and writes under `.lbo/`.
- The process grants no deploys and no merges to a production branch. Your project's own approval rules apply.

## What is in the repository

```
SKILL.md                    the process, loaded by Claude Code
scripts/lbo.py              the helper
templates/lbo.config.json   the config that `init` copies into a project
templates/prompts.md        ticket template and prompts: epic review, assumption check,
                            coding brief, review round, design question
docs/config.md              every config key
docs/baseline.md            the measurements the process is based on
tests/test_lbo.py           tests for the helper
```

## Tests

```bash
python -m unittest discover -s tests -v
```

The tests build throwaway git repositories in a temp folder.

## Status

Early. The process has been used on a handful of real builds. The name-based test matching is deliberately simple, and the thresholds in the config template are starting points, not findings. Expect to tune the config per project.

## License

MIT. See [LICENSE](LICENSE).
