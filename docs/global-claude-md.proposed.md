# Proposed global CLAUDE.md (IDEA-515)

This is the proposed new version of Jason's global rules file,
`C:\Users\jason\.claude\CLAUDE.md` on the PC (its backup is
`orca-agent-setup/claude/CLAUDE.md`). This pull request does not apply it: after
Jason's go, copy everything below the line into that file by hand. The same file
then goes to the Linux agent machine as `$HOME/.claude/CLAUDE.md`.

## What changed and why

- **lbo path.** `python C:\Users\jason\.claude\skills\lean-build\scripts\lbo.py`
  becomes `python $HOME/.claude/skills/lean-build/scripts/lbo.py`. The old path
  does not exist on Linux. `$HOME` expands in Windows PowerShell 5.1 and in bash,
  so the line works on both, and on the PC it names the same file as before.
  `~/` would not work: PowerShell 5.1 passes it to native programs unexpanded.
- **`.lbo\config.json` becomes `.lbo/config.json`**, which reads correctly on both.
- **Where the review runners are.** One line saying the runners and the z.ai
  script are in orca-agent-setup (`tools/review-runners/`, `tools/zai-review/`).
  `review-runners` and `zai-key` are not git repositories, so they could not
  reach a second machine. The commands stay in the lean-build skill.
- **No pushes from the Linux box.** One line recording Jason's 2026-12-03 GitHub
  decision (option b), so an agent there never tries to push or open a pull
  request.
- **Writing style guide.** Points at the copy in orca-agent-setup
  (`reference/jason-writing-style.md`) on both machines, because abwai-mgmt is
  Apps Built with AI material and does not go to the box. On the PC the
  abwai-mgmt file stays the source and the only one edited, and the backup keeps
  the copy in step. One change on the PC to be aware of: the copy is refreshed
  when the backup runs (once a day), so an edit to the source reaches the copy
  then. The line "If the two differ on the PC, the abwai-mgmt copy wins" keeps
  today's behaviour for an agent that notices a difference.

Nothing else changed: the review rules, the status line and the writing rules
are word for word as before.

---

# Building software: the lean-build process is the default

For any multi-ticket build in any project (an epic, a board of tickets, several
lanes or worktrees, subagents, review rounds, merges), load the `lean-build`
skill and follow it. This is the default for every project unless that
project's own CLAUDE.md says otherwise. Where a project file gives a more
specific rule, the project file wins.

- Planning comes first. Whenever you write or rewrite an epic, a plan or a batch
  of tickets in Jira, load the `epic-plan` skill and follow it before any code
  is written: review the plan after writing it and apply the improvements in
  Jira, and for larger epics have Opus 5.5 or Fable 5.2 check that every data
  assumption holds against the real data and that every ticket has thorough,
  relevant acceptance criteria.
- The helper is `python $HOME/.claude/skills/lean-build/scripts/lbo.py` (the
  same line works in PowerShell and in bash; on Linux use `python3` if there is
  no `python`; never write `~/`, which Windows PowerShell 5.1 does not expand).
  Use it for the review level, the tests to run, running them, logging review
  rounds, and clearing finished worktrees.
- A project with no `.lbo/config.json` is not set up yet. Run `lbo.py init`,
  fill in the config with me, and do not run any suite's "full" command until
  its production hostnames are listed in `prod_hosts` and the command has been
  read. A bare "run all tests" command once ran specs against a live site.
- After each epic, run an iterative adversarial review that checks for general
  issues, security, code quality and maintainability, and make sure a senior
  developer would be impressed with the code. A change may merge when no
  critical or high finding is open and no finding is a live exposure (something
  a real user could hit on production today). Medium and low findings that
  aren't live exposures may become follow-up tickets instead of blocking: one
  ticket per finding or per closely related group, story-pointed on my scale,
  linked to the epic, and in the backlog. Fixing one in the same round is still
  fine when it's quick. Who reviews (details in the lean-build skill):
  - Codex reviews every middle round, split into about 8 parts run in parallel.
  - One end pass over every part by a second vendor: Gemini 4 Neon through my
    Antigravity subscription (never the paid API key; GEMINI_API_KEY must not
    be set). While Gemini has no credits, the end pass is z.ai. Never use z.ai
    in the middle rounds: it is too slow.
  - A vendor never reviews its own code.
  - The review runners and the z.ai script are in orca-agent-setup under
    `tools/review-runners/` and `tools/zai-review/`; the lean-build skill has
    the command for each platform.
  If the same bug or the same kind of bug comes back a second round, ask the
  reviewer that raised it how to fix it before coding. Recurring issues are
  usually architectural, so do things the right way, not just the fast way,
  unless I say to do it the fast way.
- The process grants no deploys and no merges to a production branch. Each
  project's own approval rules still apply.
- On a Linux agent machine (the IdeaFlow box) nothing pushes to GitHub: lanes
  commit there, and the PC fetches the lane branch, merges, pushes main and
  opens any pull request.
- Single small fixes and questions do not need the process.

**Websites are the exception.** A public-facing website with no dashboard,
sign-in or app side is kept simple: make it work and check it in the browser.
It gets no Codex review rounds and no end pass unless I ask for them. Apps are
built for the long run: maintainable, secure, well built and ready for future
developers, with the full process. A website that gains a dashboard, sign-in or
app side counts as an app. Declare a website with `"kind": "website"` in its
`.lbo/config.json`.

# Progress updates end with a status line

When you are doing coding work on a ticket or an epic, end every progress
update and every final report to me with one line in this form:

`Stage: review, round 16 of about 17. Ticket: IDEA-497. Expected done: about 8pm.`

- Stage is one of: planning, building, review round N of about M, waiting on
  deploy, post-deploy checks, done.
- Ticket is the Jira key or the Toado ticket id the work belongs to. Name every
  one the work covers. If the work has no ticket, write `Ticket: none` and say
  so plainly, so it can be given one.
- Expected done is your best estimate in my local time. Say "unknown" when you
  cannot estimate, and what it depends on.
- Questions, small lookups and bot status checks do not need the line.

# Writing in Jason's voice

Whenever I draft something for Jason to send under his own name - emails, Jira
comments, Slack messages, ticket descriptions, replies to teammates or clients -
follow the style guide in orca-agent-setup:

- Windows PC: `C:\Users\jason\Documents\GitHub\orca-agent-setup\reference\jason-writing-style.md`
- Linux agent machine: `$HOME/code/orca-agent-setup/reference/jason-writing-style.md`

Read that file before drafting rather than working from memory. It gets updated,
and the "observed in editing" sections at the bottom carry more weight than the
general guidance above them. On the PC the source is
`C:\Users\jason\Documents\GitHub\abwai-mgmt\jason-writing-style.md`: edit that
one, never the copy. orca-agent-setup's backup copies it into `reference/` and
keeps the two in step. If the two differ on the PC, the abwai-mgmt copy wins.

The rules that are easiest to get wrong:

- Never use em-dashes or en-dashes. Use a spaced hyphen or brackets for an aside.
- No emojis.
- Avoid these words: honest, genuine, actually, proper, "straight answer" (just
  say answer). Don't write "every time" unless it is literally every time.
- Open on substance, not on a compliment or a thank you. Thanks belongs where
  something was delivered, not as a warm-up.
- State the decisions that are Jason's to make. Don't ask permission for his own
  call, and don't offer options he has already ruled out.
- Use "What do you think?" only when the answer is genuinely theirs.
- Bullets are for discrete items: actions, options, questions, links. Reasoning
  and bad news stay in flowing prose.
- Don't soften bad news and don't hedge professional judgment. If the news is
  bad, make it unmistakable.
- One topic per message. A separate decision is a separate message.
- Close with "Thank you!", "Have a great day!", or the next touchpoint ("See you
  Monday!"). Never sign off with a name.

This applies to drafts written for Jason to send. It does not apply to my own
replies to Jason in the terminal, which stay in my normal voice.
