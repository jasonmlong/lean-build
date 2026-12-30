# Config reference

`.lbo/config.json` lives in the project's main checkout. Lane worktrees without their own copy read that one. All paths are globs from the repository root: `**` crosses folders, `*` stays within one, `?` is one character. Keys starting with `_` are comments and are ignored.

## Top level

| Key | Default | Meaning |
| --- | --- | --- |
| `kind` | | `website` for a public-facing website with no dashboard, sign-in or app side: `LBO level` returns level 0 (no review rounds, no end pass) whatever the labels, size, modules, `default_level`, sensitive paths or refuted assumptions, and notes any sensitive path touched. The one thing that raises it is `min_level_paths`: a changed file that matches gets the level written there. Remove it once the site gains an app side. Any other value, or none, means the full process |
| `base_branch` | `main` | The branch a lane is compared against. `--base` overrides it per call |
| `default_level` | `2` | Review level when no label is recognised |
| `level_labels` | | Map of ticket label to starting review level (0 to 3) |
| `sensitive_paths` | `[]` | A diff touching any of these is level 3 |
| `min_level_paths` | `{}` | Map of glob to a minimum level, for example `{"backend/**": 2}`. A diff that matches several gets the highest. Works for websites too, for example one risky file |
| `size_limit_lines` | `600` | A diff with more added plus removed lines goes up one level |
| `module_depth` | `2` | Path segments that make a "module". Three or more modules touched means at least level 2 |
| `forced_full` | `[]` | A diff touching any of these runs every suite in full (tier 1 and up) |
| `prod_hosts` | `[]` | Production hostnames. Test files that name one are never selected, and the script warns before a full run |
| `max_fraction` | `0.4` | If the selection exceeds this share of a suite's test files, run the full suite |
| `max_files` | `80` | If the selection exceeds this many test files, run the full suite |
| `escape_min_full_runs` | `5` | `LBO report` prints "Test selection is not yet tested" while fewer full runs than this are recorded. Zero escapes over a few full runs is not evidence that test selection works |
| `lint` | `[]` | Lint commands printed for tiers 0 to 2 |
| `lint_full` | `lint` | Lint commands printed for tier 3 |
| `suites` | | Map of suite name to suite settings |

## Suite settings

| Key | Meaning |
| --- | --- |
| `cwd` | Folder the commands run in, relative to the repository root. Empty for the root |
| `files_root` | Prefix stripped from test file paths in commands. Defaults to `cwd`. Use it when the command runs from the root but expects paths relative to a subfolder |
| `paths` | Globs for the source and test files that belong to this suite |
| `test_globs` | Globs for this suite's test files |
| `match` | `contains` matches a source file's name anywhere in a test file's name (useful for CamelCase names such as `FooServiceEdgeCasesTest`). Otherwise the name must appear as a whole word between `_`, `.` or `-` |
| `forced_full` | Globs that return this suite's full run when touched |
| `always_run` | Test globs added at tier 2 whatever the diff says |
| `full` | Command for the whole suite. Read it before using it: see `prod_hosts` |
| `focused` | Command for selected test files. `{files}` is replaced by the file list |
| `file_prefix` | Text put before each file in `{files}`, for runners that need a flag per file (for example `--include `) |
| `related` | Optional command that asks the runner for tests related to changed source files, with `{files}` replaced by those source files. When set, unmatched source files are not reported as unmapped |

In any command, `{main}` is replaced by the main checkout's path. Use it for tools that a lane worktree has not installed.

## Files the script writes

| File | Contents |
| --- | --- |
| `.lbo/findings.jsonl` | One line per finding, clean round, verdict, disposition, assumption check or escape. Append-only, merged with `merge=union`. Rows from before a field existed lack it, and the report shows "not recorded" or level `unknown` for them |
| `.lbo/runs.jsonl` | One line per `LBO run`: name, lane, tier, scope, seconds, exit code, log path |
| `.lbo/runs/*.log` | Full output of each run. Ignored by git |
| `.lbo/invariants.md` | Rules the code relies on, each with the test that proves it. Written by people and agents, read by reviewers. `LBO invariants check` fails a list line that names no existing test file |

## Reviewer findings format

`LBO finding import` reads a JSON array, or an object with a `findings` array:

```json
{"verdict": "impressed", "why": "one sentence",
 "findings": [
   {"severity": "high", "class": "semantic", "file": "app/locks.py", "line": 41,
    "title": "Two requests can both pass the check before either commits",
    "detail": "the failing scenario", "fix": "the smallest change"}
 ]}
```

`severity` is `critical`, `high`, `medium` or `low`. `class` is `pattern`, `convention`, `semantic` or `test-gap`. An empty list records a clean round. `detail` and `fix` are kept up to 2,000 characters each. The line comes from `line`, or from a `file` such as `app/locks.py:41`. A finding is stored as supported when it has a file and a line, or a `path:line` reference in its detail. `--level` stores the lane's level on every row of the import. A `verdict` of `impressed`, `not yet` or `annoyed` is stored as its own row; anything else is stored as `unrecorded`.

## Assumption check format

`LBO assume import` reads the JSON array that prompt 3 returns, one object per assumption:

```json
[{"n": 1, "verdict": "consistent-with-sample", "evidence": "db/schema.sql:12, 5 sample rows"}]
```

`verdict` is `verified`, `refuted`, `unknown` or `consistent-with-sample`; anything else is stored as `unknown` with a warning. `--after-coding` marks the check as made after coding began. Where an assumption number is checked more than once, the latest row counts.
