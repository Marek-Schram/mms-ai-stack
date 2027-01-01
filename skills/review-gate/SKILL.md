---
name: review-gate
description: Check a finished code change before a person sees it. Tests run first, then Gemini attacks the change with new tests, Codex checks risky parts, and only proven bugs get fixed. Use after a build, before a pull request is marked ready, or when Marek says "review gate".
---

# Review gate

Claude builds. Other model families attack. A test decides, not an opinion.

## 0. Set up
1. Name the change: repo, base and head. For a pull request: `gh pr view N --json baseRefName,headRefOid`.
2. Check that it still merges into base: `git merge-tree --write-tree BASE HEAD`. Report a conflict first.
3. Work in a separate worktree at the head commit. Never use a folder where another agent works.
4. Do not push, comment or merge unless the task says so.

5. Write down the original request word for word, and its "done means" list. No request in writing? Ask for it, or say in the report that
   this part was not checked. Your own summary does not count, because it hides what was left out.

## 1. Tests first
Run the repo's own tests and type checks for the changed parts. Read CLAUDE.md or AGENTS.md for the commands.
Red: is it red on the base too? If yes, note it. If no, fix it before any review. A review of broken code wastes usage.
A part cannot run here (no SDK, no phone)? Run the rest and report that part as not run.

## 2. Gemini attacks (blind)
Write a brief file with: the original request and its done list, the diff, the full paths of the changed files and their callers, and the
test command. Leave out Claude's reasoning, doubts and the pull request text that argues for the change. Ask for:
- the right thing? For each point of the request: done, **missing** or **wrong**. Then **extra**: what the change does that nobody asked for
- at most 5 ways the change can fail, each with file, line, input and wrong result
- one test per claim that fails if the claim is true, in the repo's own test style, saved as a file
- tests that run the code. A test that only reads source text proves nothing about behavior

Run it with council, in the background, with a run folder you keep. `<council>` is `~/.claude/skills/council` or `~/.agents/skills/council`:
`python3 <council>/scripts/ask.py gemini --brief BRIEF --cwd WORKTREE --write auto`
Gemini can open files by path but cannot run commands, list folders or use git. Paste in what it needs.
Council missing or failing twice: `agy -p "Read BRIEF and answer it" --sandbox --add-dir WORKTREE`.

## 3. Run Gemini's tests
Copy each test into the worktree and run it.
| Result | Meaning |
|---|---|
| Fails on head, and the test is right | Proven bug. Go to step 5. |
| Fails on head and on base | Old bug. Report it. Do not fix it here. |
| Passes | Claim refuted. Keep the test only if it covers something new. |
| Does not compile or tests the wrong thing | Repair it once. Then drop the claim. |
| Only reads source text | Does not decide the claim. Write one that runs the code. |

Missing, wrong and extra points are checked by reading the code and running it, not by opinion. Missing or wrong: treat it as step 5.
Extra: do not remove it by yourself. List it.

## 4. Codex, only for risk and only with usage left
Risky: sign-in, keys, payments, data loss, sync, permissions, locks, blocking rules, concurrency.
Check `t3 usage limits`. Skip Codex when its session or week has under 20% left, or the reading is over 6 hours old.
Reset time has passed? The old reading is void: get a new one, or skip. Say that you skipped it and why.
Same blind brief, only the risky files: `ask.py codex --brief BRIEF --cwd WORKTREE`. Turn each claim into a test (step 3).

## 5. Fix what a test proved
Fix the cause, not the test. Run the new test, then step 1 again. At most 3 rounds. Then ask Marek.
Do not act on a claim that no test proves. List it as "not proven".
A proven claim that is a deliberate trade-off is not yours to fix. Show Marek the cost of each side in one line.
Git has no name set? Use the repo's no-reply address for that one commit. Do not change the git settings.

## 6. Clean up and report
Remove the worktree if nothing in it is needed. Stop servers, daemons and emulators you started.
Report two parts. **Right thing:** missing, extra, wrong, one line each, or "all points done". **Works:** tests (command, counts), claims made, proven, refuted, fixed, not proven, and which reviewers ran.
Never write "passed" for a check that did not run.
