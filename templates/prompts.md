# Prompts and templates

Copy the block you need. Text in CAPITALS is filled in by the conductor.

## 1. Ticket or inbox item

```
Title: WHAT CHANGES, IN THE USER'S TERMS
Labels: ONE OR MORE OF THE level_labels IN .lbo/config.json

Why: ONE OR TWO SENTENCES.

Acceptance criteria
- Given ..., when ..., then ...
- (one per behaviour, including the failure paths and what a second device or a retry sees)

Assumptions (each names where to check it)
1. CLAIM. Check: FILE PATH, TABLE.COLUMN, OR ENDPOINT.
2. ...

State and concurrency (required for backend work)
- Who is the one writer of each field this touches:
- What happens when two requests do this at once:
- What must stay true afterwards (the invariants):
- Tenant or business scoping of every read and write:

Out of scope:
```

A small inbox item needs only the title, one acceptance line and a label.

## 2. Epic review (a different model from the one that wrote the epic)

```
Review this epic and its tickets before any code is written. Do not write code.

Return, in this order:
1. Missing or untestable acceptance criteria, per ticket.
2. Tickets to split, merge or reorder, and why.
3. Anything underspecified: name the decision that is missing and who must make it.
4. State and concurrency: for each ticket that writes data, is the one writer named,
   is the two-requests-at-once case answered, is tenant scoping stated?
5. Assumptions that are missing from the Assumptions lists.

Be specific and brief. One line per point. No praise, no summary.

EPIC AND TICKETS:
```

## 3. Assumption and data check (read-only)

```
You are checking assumptions, not reviewing design. You may read the repository and the
files in SNAPSHOT_DIR (schema and sample rows). You may not write, and you may not guess.

For each numbered assumption below return one JSON object:
{"n": 1, "verdict": "verified" | "refuted" | "unknown" | "consistent-with-sample",
 "evidence": "path:line or table.column and what it shows"}

"unknown" is the right answer when the evidence is not in what you can read.
Use "consistent-with-sample" when the only support is the sample rows and the claim is about
all rows. "verified" requires a schema constraint, a code path that enforces it, or a full
read-only count.
Return a JSON array and nothing else.

ASSUMPTIONS:
```

Log the reply with `LBO assume import FILE --ticket KEY`. On a level 3 ticket,
consistent-with-sample counts as unknown until a constraint or a read-only count backs it.

Refuted goes back to the ticket writer with the evidence. Unknown goes to the person who owns the product.

## 4. Coding brief (every build or fix agent)

```
Lane: NAME. Branch: BRANCH at HEAD. Worktree: PATH.
Do: THE TICKET, OR "the findings in FILE".
Do not touch: FILES OR AREAS.

Tests: run `python LBO tests --tier 0` and run what it prints, through
`python LBO run --name NAME --scope focused --tier 0 -- COMMAND`. That command returns
when the run ends. Never poll a log, never sleep-and-check, never start the full suite.
This lane's database is DB_NAME and its port is PORT. Do not use any other.

Code rules: no comment unless it records why. No commented-out code. Follow CLAUDE.md.
Every fix carries a test proven to fail without it (commit, revert the fix, see it fail, restore).

Environment traps: PASTE THE PROJECT'S LIST.
Stop every server and test run you start.
Workspace board: set only your own column, with one plain line, when you start, when somebody has to look and when you finish: `orca worktree set --worktree active --workspace-status in-progress --comment 'WHAT YOU ARE DOING'` (todo, in-progress, in-review, completed).
Report in under 150 words: commit SHAs, one line per finding or criterion, which tests ran.
Anything longer goes in a file; give the path. Message the conductor when done.
```

## 5. Adversarial review round (one prompt per part)

For a big diff (the merged epic, a level 3 change) split into about 8 parts of 8 to 14 files each, by area, and write one of these per
part; a small ticket is one part. Codex runs the first round; the end pass (Gemini, or z.ai while Gemini has no
credits) uses the same prompt once, as the second and last round of a security, money or migration change. z.ai cannot read files, so for z.ai paste the
diff and the test files under the last line instead of giving the git command.

```
Review this part of an epic as a senior developer who has to maintain it. This is round N,
part PART NAME. Check for general issues, security, code quality and maintainability, and say
whether a senior developer would be impressed with this code. Critical and high findings, and
anything a real user could hit on production today (a live exposure), block the merge; mark a
live exposure in its detail. Medium and low findings are ticketed, so rate severity carefully.
WHAT THE EPIC DOES, IN TWO SENTENCES.
[Level 3 end pass only: Assumptions this work relies on, checked by another reviewer:
LIST WITH EVIDENCE. Spot-check the ones this part depends on. If one is false, report it
as a semantic finding with the evidence.]
Files in this part: FILE LIST. Read `git diff BASE HEAD -- FILES` and the files themselves.
Earlier rounds' findings, all fixed, each with its invariant and proving test: LIST.
Do not re-raise a fixed finding unless its fix is wrong or incomplete; if so, say which.

Already enforced, do not report: the lint rules in LINT_CONFIG, and every invariant in
.lbo/invariants.md (read it; if you think one is false, say which and show the code).

Look for: security (auth, tenant isolation, injection, secrets), bugs (races and lock order,
two requests at once, error paths and partial failure, data loss, paying or sending twice),
migrations on real data, code quality, and tests that would still pass with the fix removed.
Read the test files as well as the source. Give file:line evidence for every finding.
If the code meets the bar, say impressed. Do not raise speculative findings to fill the list.

Return JSON and nothing else:
{"verdict": "impressed" | "not yet" | "annoyed", "why": "one sentence",
 "findings": [{"severity": "critical|high|medium|low",
               "class": "pattern|convention|semantic|test-gap",
               "file": "path", "line": 123, "title": "the defect in one sentence",
               "detail": "the failing scenario: inputs or state, then the wrong result",
               "fix": "the smallest change that removes it"}]}

A finding without a file and line is logged as unsupported.

class: "pattern" only if a lint or AST rule could catch it; "convention" if it breaks a rule
written in CLAUDE.md; "test-gap" for a missing or vacuous test; otherwise "semantic".

DIFF AND THE TEST FILES IT TOUCHES:
```

Save each part's reply as `.lbo/reviews/<lane>-code-r<N>-<reviewer>-<part>.json`, then:
`python LBO finding import FILE --round N --reviewer NAME`.

## 6. Design question (the same kind of bug comes back in a second round)

Ask the reviewer that raised the findings.

```
Rounds on this area keep finding new variants of the same problem: LIST THE FINDINGS.
Stop reviewing. How would you build this so the whole class cannot occur?
Recurring issues are usually architectural. Give the right fix, not the fastest one.
Give the design: who owns each lock or field, the order of operations, what is checked
where, and the invariants that must hold. Then list the tests that would prove it.
```

Hand the answer to the fix agent with "build exactly this". Add its invariants to
`.lbo/invariants.md`.

## 7. Fresh full pass (only when Jason asks for one)

Use prompt 5 on the lane's whole diff from its base, in a new reviewer session, with no
earlier findings or verdicts. Give it the lane's purpose and the areas you trust least.
