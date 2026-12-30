---
name: lean-build
description: How to take a multi-ticket software build from a ticket or an epic to a deploy with fewer review rounds and less test time. Uses a helper script (lbo) that picks the review level, picks the tests, runs them without polling, logs review findings and clears finished worktrees. Use when orchestrating tickets, lanes, subagents, adversarial reviews, tests or merges, or when the project has a .lbo folder.
version: 2026-12-30
---
# Lean build orchestration

You are the conductor of a build that spans several tickets. This process is built on a measured baseline of two production projects, about three weeks of AI-driven work each (see `docs/baseline.md`). What it found decides the order of everything below:

- **84 to 86% of review findings are semantic** (races, lock order, tenant scoping, state, migrations). Lint-catchable findings are 4 to 8%. Quality is won before coding and in the design, not in the linter.
- **A quarter to a third of lanes run nine or more review rounds.** That tail is the main cost of review. The wait for a reviewer is not (a median of four minutes per call).
- **Tests take 20 to 24% of agent time.** Most of it is focused runs, polling logs, and queueing behind shared resources, not the full suite.

`LBO` below means `python <this skill's folder>/scripts/lbo.py`, run from inside the project checkout or worktree. Prompts and the ticket template are in `templates/prompts.md`. If the project has no `.lbo/config.json`, run `LBO init`, fill the config with the user, and commit `.lbo/`.

**Websites are the exception.** A public-facing website with no dashboard, sign-in or app side is kept simple: make it work and check it in the browser. It gets no Codex review rounds and no end pass unless the owner asks for them. Apps are built for the long run: maintainable, secure, well built and ready for future developers, with the full process. A website that gains a dashboard, sign-in or app side counts as an app. Declare a website with `"kind": "website"` in `.lbo/config.json`: `LBO level` then returns level 0 (gates only) for every lane, whatever its labels, size or sensitive paths. A website may name a risky file in `min_level_paths` (a form handler, say): a lane that changes it gets the level written there, and is reviewed as section 4 says for that level. Otherwise level 0 overrides every review requirement below, the end-of-epic review included; when the owner does ask for a review, run it as section 4 describes. If the diff touches a sensitive path, `LBO level` says so: check that the site has not become an app, and if it has, remove the key. Before any website on Cloudflare goes live, run the Site Ops Cloudflare launch checklist at https://jhmedia.atlassian.net/wiki/spaces/SITEOPS/pages/3042803713/Cloudflare+launch+checklist+and+lessons+log and add any new lessons to its log there. That page is the one copy, so nothing from it is copied into this repository.

## 0. Guardrails: no plan balloons (Jason, 9 December 2026)

IdeaFlow's business scoping grew from a few real leaks into 103 tickets, about 53,500 lines and 10 to 12 weeks, with lanes running 20 to 30 review rounds, to protect one outside user. These rules stop that, on every app project. They override anything later in this skill that allows more.

1. **Budget per epic.** Every epic gets a budget when Jason approves it: points and calendar days. The default is at most 2 weeks and about 40 points. The plan shows the first release to users within 2 days of starting, then a release at least every 2 to 3 days. Record it in the epic's description: `Budget: N points, M days, approved <date>`, so watchers can read it from Jira.
2. **Growth tripwire.** If a plan or a build grows more than 25% past its budget (points, tickets or days), work on it stops and it goes to Jason through Bot Orchestrator with three options: cut it back to budget, ship what is done and split off the rest, or raise the budget. No planner, reviewer or agent grows scope on their own.
3. **Findings never grow the ticket.** Anything a review finds outside the ticket's own change becomes a follow-up ticket in the backlog. An inventory or audit ("every place that reads X") produces a backlog, not a plan. Turning one into a plan needs Jason's go, with a size.
4. **Size the fix to the real risk.** Before security work is planned, the plan states who is exposed today (how many real users or businesses, from a read-only count) and what it would take to trigger it. A small exposure gets a small fix.
5. **Small tickets, capped reviews** (section 4 has the table). No ticket over 3 points: split bigger work before it starts. Points measure complexity and effort, never lines of code (Jason, 2026-12-23: "points should be complexity and effort"). 1 is a clear, quick change that follows a pattern already in the code. 2 has several parts that must fit together, or one real unknown. 3 is hard: complex logic, or data, money, security or concurrency work that needs careful thought. Copied, moved or generated code and long tests add no points by themselves. A diff heading past about 450 lines is only a sign to check whether the ticket should be split; it never sets or raises its points.
6. **Tests.** Lanes run only the tests for what they touched. Each project runs one full suite per release, at most once a day, on its own machine, before the release goes out (no paid CI).
7. **Releases.** Each active project ships as a stream of small releases, one a day or every other day, with one approval from Jason per release. Unfinished work ships hidden behind a per-business or per-feature switch where the project has one.

Websites keep their own rule above.

## One owner per piece of work (Jason, 15 December 2026)

1. **No code without a ticket, and no ticket without one owner.** Before starting, set the assignee and move the ticket to In Progress. If someone else already owns it, ask through Bot Orchestrator instead of starting.
2. **Check first.** Before starting, look at the ticket's assignee and at open pull requests that name the same ticket or touch the same files (`gh pr list`, `gh pr diff`).
3. **A bug in someone else's work goes to its owner** as a comment on their ticket, not a second fix, unless they agree.
4. **Label agent work "agents"**, and assign it to the agents' Jira user once it exists.

## 1. Intake: get the ticket right before any code

Work arrives two ways: a lightweight inbox of small items (a kanban or bug-capture tool) and a tracker for larger work (Jira or similar). Both end at the same place: acceptance criteria and checked assumptions.

- **Inbox item** (front-end fixes, improvements, small features). Give it one acceptance line and a label. Batch small items into one lane. If it would touch three or more modules, the schema or a sensitive path, promote it to a tracker ticket.
- **Tracker epic** (anything complicated). Write tickets from the template (prompt 1). Then, in order:
  1. **Epic review** by a different model from the writer (prompt 2). Recommendations go to the user.
  2. **Assumption and data check**, read-only (prompt 3), against the repository and a snapshot of the schema with sample rows. Refuted goes back to the writer with the evidence. Unknown goes to the user. Never let a model guess here. Log the verdicts with `LBO assume import FILE --ticket KEY` (add `--after-coding` for a check made once coding has begun), and pass `--ticket KEY` to `LBO level`: a refuted assumption logged after coding began raises the level, and `open_assumptions` lists what is still unproven. On a level 3 ticket a claim about all rows that only the sample rows support (`consistent-with-sample`) is not verified until a schema constraint or a read-only count backs it.
  3. The user approves the batch, with its budget (section 0). A ticket over 3 points is split first.

For any ticket that writes data, the **State and concurrency** block of the template is required. It is where most later findings come from: name the one writer of each field, answer "what if two requests do this at once", state the tenant scoping, and list what must stay true. Put those invariants in `.lbo/invariants.md` with the test that proves each.

## 2. Build in lanes, with bulk kept out of your context

- **Show where each lane is.** The agent of a workspace sets its own column on Orca's workspace board, with one plain line and no hash, when it starts, when somebody has to look and when it is finished: `orca worktree set --worktree active --workspace-status in-progress --comment 'Building the contact page'`. The columns are `todo`, `in-progress`, `in-review` (a person or another agent has to look) and `completed`. Only its own workspace.
- **One worktree per lane.** Independent lanes run at the same time, each with its own agent. Launch independent agents together, in one turn.
- **Isolate, do not queue.** Each lane gets its own test database and its own ports, named in its brief. A shared lock that every lane waits on cost one project half its test time. Serialize only what cannot be isolated, such as a reviewer that allows one call at a time.
- **Narrow briefs, capped reports** (prompt 4). Each agent gets one lane, the exact files or findings file, the test commands, the environment traps, what it must not touch, and a 150-word report cap. Longer material goes in a file and the report gives the path.
- **Never read an agent's transcript or poll its output.** Wait for the completion notice.
- **Findings travel as files.** A reviewer's output is saved to a file; the fix agent's brief names the file. You do not retype findings.
- **Cheaper model for mechanical work**: fixes to a decided design, merge preparation, test runs, classifying findings. Keep the strongest model for tickets, design and orchestration. When you start a worker or subagent, name the model: Sonnet for build, fix, test and merge lanes; Opus only for the conductor, planning and design questions.
- **Comments.** No comment unless it records why. No commented-out code.
- **Never use git stash across worktrees.** To prove a test fails without its fix, copy the file aside or use `git diff > patch` and `git apply -R`.
- **Push every lane's branch at each step.** The `.lbo` ledger merges cleanly across branches and machines, so commit it with the work. On a machine without GitHub write access (the IdeaFlow box), commit instead of pushing; the PC fetches the branch (section 5).

## 3. Tests: the script chooses, and nobody polls

Ask the script what to run. Do not decide by judgment and do not start a full suite in a feature lane.

```
LBO tests --tier N        # prints the commands for this diff
LBO run --name NAME --scope focused|full --tier N [--cwd DIR] [--timeout MIN] -- COMMAND
```

`LBO run` blocks until the command ends, writes the whole output to `.lbo/runs/`, prints the last lines and the result, and records the duration. Start it as a background task and wait for the notice. **Never write a sleep-and-grep loop on a log.** One argument after `--` is run as a shell line. Several arguments reach the program literally on Linux and macOS (`shlex.join`); on Windows they are joined with `list2cmdline` and run by `cmd.exe`, which still reads `|`, `&`, `<`, `>` and `^` in an unquoted argument, so quote those yourself there.

**Focused in the lane, one full run per release.** A lane runs only the tests for what it touched: each fix runs its new test (with the expect-fail proof) plus the tests covering the edited files (`LBO tests --tier 0`). No full suite in a lane. The project runs one full suite per release, at most once a day, on its own machine, before the release goes out; `LBO run --scope full` refuses a second full run in a day unless given `--reason "<text>"`, which `LBO report` lists. Every run goes through `LBO run --timeout N`. On a timeout lbo stops the command and every process it started (the whole process tree on Windows, the whole process group on Linux and macOS), then removes any Docker container named after the run: it exports `LBO_RUN_ID`, so a script that starts a container should name it `$LBO_RUN_ID` (or `$LBO_RUN_ID-<suffix>`, or use it as the Compose project name, or label it `lbo.run=$LBO_RUN_ID`). Containers named any other way are not touched, so still bound the container itself (a per-test timeout plus a container-level limit) and stop any container you start.

| Tier | When | What runs |
| --- | --- | --- |
| 0 | Inside a coding agent's loop | Lint on changed files, the tests it touched, tests matched to changed files |
| 1 | The lane is ready for review | Tier 0 on the whole lane diff, plus the suite's related-tests command if configured |
| 2 | Lanes merged onto the integration branch | The same against production's branch, plus the always-run list |
| 3 | Release | Every suite in full, the page walk and the project's quality gate. Once per release, at most once a day, in the integration lane |

- **A full command is dangerous until it has been read.** On one project a bare end-to-end "run everything" command ran 21 specs that were hard-coded to the production site, signed in there and acted on it for two hours. Before the first full run of any suite on a project: search its test files for production hostnames, list those hosts in `prod_hosts` in the config (the script then refuses to select such files and warns about the full command), and make the full command name the folders it may run. Never run a bare "all tests" command for a browser or API suite you have not checked.
- **Proof runs use `--expect-fail`.** When proving a test fails without its fix, run it with `LBO run --expect-fail ...`. It reports "failed as expected", or flags a vacuous test if the run passes, and the report counts proofs apart from real failures.
- The script returns the full suite by itself when the diff touches a forced-full path (fixtures, migrations, models, lockfiles, config) or when the selection is a large share of the suite.
- If it lists **unmapped** files, pick their tests by hand and say so in the report.
- **Escapes.** When a tier 3 run fails a test that tiers 1 and 2 skipped, log it: `LBO escape --test X --reason Y`, then add the path to `forced_full` or the test to `always_run`. Selection is trusted only while escapes stay near zero.
- A full suite that fails for environmental reasons is not a gate. If the full run is not clean on the main branch, fix that first (run it in the project's container, in parallel) before relying on it.

## 4. Review: the level is computed, the bar is fixed

```
LBO level --labels LABELS [--ticket KEY] [--refuted]
```

| Level | Applies to | Review (cap) |
| --- | --- | --- |
| 0 | Wording, screen-only changes, copy, layout, config, small inbox items | Tests and a browser check. No AI review |
| 1 | Isolated UI, bounded single-module changes | One round, by Codex |
| 2 | Ordinary backend changes, three or more modules | One round, by Codex |
| 3 | Security, money, migrations (auth, tenant isolation, concurrency, data deletion) | At most two rounds: Codex, then the second-vendor end pass (section 6) |

`LBO level` prints `max_rounds`; `LBO finding import --level N` refuses a round past that cap unless `--over-cap "<who approved>"` is given. After the cap, an open critical or high finding, or a live exposure, goes to Jason (through Bot Orchestrator, or directly); medium and low findings become follow-up tickets (see "Done"). Tickets are at most 3 points, and a diff past about 450 lines is looked at for a split, so a lane's review is small.

The diff can only raise the level: sensitive paths force level 3, a large diff or a refuted assumption adds one. An epic with two or more lanes gets one review of the merge itself, under the same caps: one Codex round, or two for an epic that touches security, money or migrations.

**The standing rule, which the levels serve:** after each epic, run the review above (general issues, security, code quality and maintainability, and whether a senior developer would be impressed with the code), within the round caps. A change may merge when no critical or high finding is open and no finding is a live exposure (see "Done" below); lesser findings become follow-up tickets. If the same bug or the same kind of bug comes back a second round, ask the reviewer that raised it how to fix it before coding. Recurring issues are usually architectural, so do things the right way, not just the fast way, unless told to do it the fast way.

**Who reviews when (Jason, 30 November 2026; replaces every older "z.ai is the second reviewer" rule):**

1. **Codex reviews every middle round.** It is the primary reviewer and finds most of the real high and medium issues. Split the work into parts (below) and run the parts in parallel.
2. **One second-opinion pass at the end, for security, money and migration changes only.** After the Codex round, run one pass over every part with the end reviewer, verify each of its findings yourself and fix what is real. That pass is the second and last round; confirm the fixes with tests, not another round.
   - The end reviewer is **Gemini 4 Neon through Jason's Antigravity subscription** (section 6). On real code it found serious issues Codex had missed, including two that would have broken production.
   - **While Gemini has no credits, the end pass is z.ai.** z.ai never runs in the middle rounds: it is several times slower, allows one call at a time and finds mostly lows.
3. **A vendor never reviews its own code.** If Codex wrote a lane, review it with Gemini (or z.ai) plus Claude instead.

So: ordinary changes get one Codex round; security, money and migration changes get Codex, then the end pass, and no more.

**Review in parts.** Where a round covers a big diff (the merged epic, or a level 3 change), split it into about 8 parts of 8 to 14 files each, by area (for example: write guard, paid work, capture, Undo, frontend). A whole-epic prompt gives shallow findings. One prompt per part (prompt 5): what the epic does, the files in the part, the `git diff <base> HEAD -- <files>` to read, the earlier rounds' findings marked fixed with their invariant and proving test, not to re-raise a fixed finding unless its fix is wrong or incomplete (and to say which), what to look for, and "if the code meets the bar, say impressed; do not raise speculative findings to fill the list". Store each answer as `.lbo/reviews/<lane>-code-r<N>-<reviewer>-<part>.json` and import it.

Rules for every round:

- **Gates first.** No reviewer sees a lane until tier 1 is green.
- **A different vendor from the coder.** Codex is the default lane and middle-round reviewer (in the baseline it reproduced failures and had the fewest findings recorded as wrong). The end reviewer joins once, on level 3 changes only.
- **Right over fast.** When a finding points at the structure (who owns a lock, where a check lives, two copies of one rule), fix the structure. Do not add a patch per symptom to save a round.
- **Use prompt 5.** It names what is already enforced, points at `.lbo/invariants.md`, includes the test files, and asks for JSON. Give a focused diff or named files, never the whole epic.
- **Log the round**: `LBO finding import FILE --round N --reviewer NAME --level L`. A clean round is logged the same way with an empty list. Always pass `--level`: the report compares reviewers only within the same level and round. The import keeps each finding's detail, fix and line, labels a finding with no file and line as unsupported, and records the reply's verdict.
- **Verify every finding before acting**, then record it: `LBO finding dispose --id ID --real yes|no --became fix|rule|test|invariant|declined`. Reviewers are confidently wrong sometimes, and an unrecorded disposition cannot be measured later. When you change a finding's severity, record it too: `--severity critical|high|medium|low`. The report counts the corrected severity and shows how often each reviewer was raised or lowered.
- **Every fix carries a test proven to fail without it.** Commit, revert the fix in a way that reproduces the bug, see the test fail, restore. Check the reverted line is present before trusting a failure.
- **Done** (Jason, 9 December 2026: "change the rules so that we can have follow-up tickets"). A change may merge when no critical or high finding is open and no finding is a live exposure, meaning something a real user could hit on production today. Medium and low findings that are not live exposures may become follow-up tickets instead of blocking: one ticket per finding, or per closely related group, each story-pointed on Jason's scale, linked to the epic and in the backlog. Fixing a finding in the same round is still fine when it is quick. Never drop a finding without either a fix, a ticket or a recorded `declined` disposition, and never ticket a critical, high or live-exposure finding: those get fixed first. "Clean" elsewhere in this skill means nothing blocking by this rule.
- **Handle end-pass findings with care.** Gemini is precise (29 of 29 findings real or partly real in our trial) but rates about half one level too high and repeats an issue across parts. Before fixing, mark each REAL, PARTLY REAL or WRONG against the code, set the severity yourself (and record it with `dispose --severity`), merge duplicates and check a later commit has not already fixed it. Rejected findings get a disposition with evidence and are named in the next round's prompt. On level 3 the end pass also receives the list of verified assumptions with their evidence (prompt 5's optional block) and spot-checks the ones its part depends on.
- **Close each real finding with four things:** the code fix (following the design, not a widened bypass), a new test proven with `LBO run --expect-fail`, an invariant line in `.lbo/invariants.md`, and `LBO finding dispose`.
- **Many findings: up to three parallel fix lanes** split by file area, each in its own worktree and branch, its own test database and container prefix. Only one lane may add migrations. Merge the side branches back into the lane branch afterwards; the `.lbo` ledgers are append-only, so keep every line from both sides.
- **When the same bug or the same kind of bug comes back in a second round, stop patching.** Ask the reviewer that raised it how it would fix it (prompt 6), give that design to the fix agent with "build exactly this", and add its invariants to the invariants file. With the round caps this is the last round, so a repeat goes to Jason with the reviewer's structural fix and a size, not into another round.
- **The caps replace the old round 5 design gate and round 8 hard stop.** Rounds do not accumulate: one for ordinary changes, two for security, money and migrations. If the cap is reached with a blocking finding, stop the lane and report to whoever runs the build (Bot Orchestrator, or the user directly): what the open findings have in common, and the options (the structural fix, a narrower scope, or accepting named residue). Findings that are outside the ticket's own change are follow-up tickets, never more rounds.

What each kind of finding becomes:

| Class | Becomes |
| --- | --- |
| Semantic | A fix with its test, and a line in `.lbo/invariants.md` when it states a rule the code relies on |
| Test gap | A test, proven to fail without the code |
| Pattern or convention | A lint rule, if it has occurred more than once. Use the linter's built-in rules first. A custom rule is admitted only if it flags the original code, passes the fixed code, has few false hits across the repo, and ships with a passing and a failing example |

## 5. Merge and ship

- **Prepare the merge while lanes are still in review.** Build the integration branch from what production runs as soon as the first lanes are clean, re-chain migrations, and run tier 2 there.
- **Ship in batches when one lane is the long pole.** Clean lanes do not wait for the slowest one.
- **Small releases.** Each active project ships a release every day or every other day, one approval from Jason per release. The first release to users is within 2 days of the epic starting. Unfinished work ships hidden behind a per-business or per-feature switch where the project has one. Tier 3 (the full suite) runs once per release, at most once a day, on the project's own machine. Merges to the production branch and deploys follow the project's own approval rules. This skill does not grant them.
- **Lanes built on the IdeaFlow box** (a Linux agent machine with read-only GitHub deploy keys, so nothing there can push). The lane commits on the box. The PC fetches the lane branch from the box (`git fetch agentbox <branch>`, where `agentbox` is the PC's SSH remote for the box's checkout), merges, and pushes main; any pull request is opened from the PC too. The box never pushes and never opens a pull request.

## 6. Vendors

| Role | Default | Notes |
| --- | --- | --- |
| Conductor, tickets, design | Claude, strongest model, interactive | |
| Hard coding: security, money, concurrency, migrations, cross-cutting | Claude subagent | |
| Bounded coding with tests given | The project's bulk coder if one is configured, else a cheaper Claude model | A vendor never reviews its own code |
| Assumption check, every middle review round | Codex | In parts, in parallel. Its quota is the one to protect |
| End-of-epic pass (and end of a level 3 lane) | Gemini 4 Neon via Antigravity, on Jason's subscription | Once, over every part. About 10 calls per quota window, so spend it here only |
| End-of-epic pass while Gemini has no credits | z.ai | Never in the middle rounds (too slow) |
| Cheap single-reviewer round at level 1 | Codex | Still a different vendor from the coder |

**Gemini only through the subscription, never the paid API** (Jason, 30 November 2026). The 22 November "never Gemini, too expensive" rule was about the paid API key and is replaced. `GEMINI_API_KEY` must not be set in any environment; the key file in `C:\Users\jason\Documents\GitHub\gemini-key\` (Windows PC only) stays on disk, unused, and its `gemini-review.sh` (which injects the key) is not used. The old `gemini` CLI's personal sign-in is retired by Google; Antigravity (`agy`) is the subscription path.

**Where the runners live.** The review runners and the z.ai script are in the private orca-agent-setup repository, under `tools/review-runners/` and `tools/zai-review/`. Below, `<setup>` is that checkout: `C:\Users\jason\Documents\GitHub\orca-agent-setup` on the Windows PC, `$HOME/code/orca-agent-setup` on a Linux agent machine. The runners are bash scripts: on Windows run them with Git Bash's `bash`, on Linux with the system `bash`.

Use the reviewer commands recorded in the project's CLAUDE.md where they differ. Treat a quota error as "pause this lane, continue the others" and say which plan stalled.

### Calling Codex (every middle round)

- **One part per call, all parts in parallel** as background jobs, from the repo or worktree directory. Each takes about 13 minutes:
  `timeout 3600 codex exec --skip-git-repo-check -s read-only -c model_reasoning_effort="high" -o <answer file> - < <prompt file>`
  Close stdin to the prompt file as shown; with an open stdin it waits forever.
- **Runner:** `bash <setup>/tools/review-runners/codex-run.sh <repo> <prompt> <out>` extracts the JSON and says RERUN when it can't.
- **Rerun a part once** if its output is empty, is not JSON, or was blocked by Codex's cyber-risk filter.
- **Not the Codex MCP server:** it has failed to connect in Claude Code sessions. Use the CLI.
- **Log each part** with `LBO finding import <answer file> --round N --reviewer codex`.
- **Ask for the verdict outright** (impressed, not yet or annoyed, and why) and treat "annoyed" as a finding.

### Calling Gemini (the end pass)

- **Runner:** `bash <setup>/tools/review-runners/gemini-run.sh <repo> <prompt> <out> <base commit> [model]`. It removes `GEMINI_API_KEY` and `GOOGLE_API_KEY`, writes `git diff <base> HEAD` to a file, and runs:
  `agy --model gemini-4-neon-high --mode plan --print-timeout 3600s --settings '{"permissions":{"allow":["read_file(*)"]}}' -p="Read the code review instructions in <prompt file> and follow them exactly ... You may only read files: do not run any commands ... The diff is in <diff file> ..."`
  The runner takes the binary from `AGY_BIN`, defaulting to the Windows PC's `C:\Users\jason\AppData\Local\agy\bin\agy.exe`; on Linux set `AGY_BIN` to the installed `agy`. It is signed in as jasonmlong@gmail.com. If a Linux machine has no working `agy`, the end pass runs on the PC over the lane branch fetched from that machine.
- **Read-only:** `--mode plan`. Asked to write a file it only drafts a plan, so tell it not to plan and to reply with the answer.
- **Permissions:** headless agy auto-denies any tool that needs a prompt, and one denial ends the run with empty output. Grant only `read_file(*)`, tell it to run no commands, and give it the diff as a file.
- **Pass the prompt as a file** with `-p="..."` (attached with `=`): a bare `-p` swallows the next flag, and a long inline prompt exceeds the command-line limit (about 32,000 characters on Windows; larger on Linux, but a file is still the rule on both).
- **Speed and quota:** about 4 to 10 minutes per part, parts can run in parallel; about 10 calls per window, then exit 3 with `RESOURCE_EXHAUSTED (429) Individual quota reached`, reset about 4 hours later. Rerun any part that hit the limit after the reset.

### Calling z.ai (end pass only, while Gemini has no credits)

- `node <setup>/tools/zai-review/zai-review.mjs <context.md> <diff file> <out.json>`: OpenAI-compatible standard (pay as you go) endpoint `https://api.z.ai/api/paas/v4/chat/completions`, key `Z_API_KEY` (the old `Z_KEY` line still works) from the file named by `ZAI_KEY_FILE`, default `<setup>/tools/zai-review/.env.local` (git-ignored, mode 600 on Linux, never printed), model `glm-5.3`, `max_tokens` 64000, `stream: true` (long reviews time out without streaming).
- The key must be a z.ai Standard API key with pay as you go balance. Never use a coding-plan key: a z.ai coding-plan subscription is for z.ai's supported tools only, and z.ai does not allow it from scripts like this one. A 401 means the key is wrong or has stray characters; a 429 with code 1113 means no balance or a coding-plan key.
- It cannot read files: the diff and the test files go in the prompt. One call at a time. Test it with a tiny request before assuming it has no credits.

## 7. Survive resets, and close out

- **`.lbo/` is the record**: `findings.jsonl`, `runs.jsonl`, `invariants.md`. Keep a short state file per build with each lane's status, level, round and what is waiting on whom. Record decisions and authorizations in memory files when they are made.
- **Do not re-litigate settled decisions or re-run checks whose results are recorded.**
- **Wake-ups cost the conductor.** Prefer one agent working through a sequence and reporting once. Batch related lanes so their reports arrive together.
- **Clear out finished worktrees.** Old lane folders have filled tens of gigabytes on one project. When a lane is merged, and again at the end of every build, run `LBO worktrees` (add `--sizes` to see the space). It lists each lane worktree as safe to remove (merged into the base branch, nothing uncommitted) or kept, with the reason. Run `LBO worktrees --remove` to remove the safe ones; it never touches a worktree with uncommitted files or unmerged commits. Tell the user what was removed and what was kept and why. Anything kept for more than a few days needs a decision from the user, not silence. Never delete a worktree folder by hand.
- **Commit and push often:** each green fix, and at least hourly. Unfinished work goes up as a labelled `wip(...)` commit that passes the pre-commit hook. Push lane branches only (on the IdeaFlow box, commit them: it cannot push, and the PC fetches them); never push or merge to main, deploy, or SSH to production (Jason does that). Never use `git stash`.
- **One agent per worktree**, and an agent never spawns helpers in its own worktree. Briefs end with a report of about 150 words so the conductor's context stays small.
- **Watchdog while lanes run:** an hourly check for stalls (no run, review or commit for 90 minutes), uncommitted work older than an hour, branches ahead of their remote, and stuck containers.
- **At a pause or the end:** stop every agent with background work, check for leftover servers and test runs by port and process, push every branch (commit it, on the IdeaFlow box), update the state file, and run `LBO report` and `LBO invariants check` (each line of `.lbo/invariants.md` must name a test file that exists; fix or remove a failing line before reviewers are told it is enforced). Give the user the report's numbers: rounds per lane, findings by class, findings recorded as wrong per reviewer, test hours, escapes, and the evidence numbers: findings that are supported, the per-level comparison of reviewers, severity corrections, verdicts, and the assumption counts (the share refuted or unknown shows whether the assumption check earns its place). Escapes are read against the number of full runs: with fewer than `escape_min_full_runs` full runs, zero escapes is not evidence that test selection works.

## 8. Environment traps go in every brief

Each agent starts with none of your knowledge of the machine. Keep the project's list in its notes and paste it into every brief. The standing ones:

- Do not edit files or run logic with inline interpreter commands (`node -e`, `python -c`). Use the editor tool or a script file.
- Never pipe a heredoc or empty stdin to a bare interpreter.
- After restoring a file from git, line endings may change. Check that an edit landed.
- Killing a background task can leave its child server running: on Windows stop it by the port's process ID (`netstat -ano`), on Linux by `ss -ltnp` and `kill` of that PID or its process group. `LBO run --timeout` already does this for the runs it starts.
- Paths: write `$HOME/...`, never `~/...`, in commands meant for both platforms (Windows PowerShell 5.1 does not expand `~` for native programs).
- Keep worktrees out of temp folders the system may clean.

## What not to save on

Do not skip the review a level requires (its cap is a ceiling, not a reason to skip the first round), run fewer tests than the tier requires, or deploy without the project's live checks to save tokens. A production defect costs more than the review that would have caught it.
