---
name: lock-lesson
description: Turn a repeated agent mistake into a check that stops it.
disable-model-invocation: true
---

# Lock the lesson

Input: a mistake the owner names, or "this session". Output: at most one new check, proved on the real mistake.

1. **Find it twice.** Search `git log`, open PR comments, past sessions and `core/corrections.md` in the second brain
   (its `x` counts repeats) for the same kind of mistake. Seen once: say so and stop. Write no rule for a one-off.
2. **Pick the first level that works.**
   1. Change the code so the mistake cannot be written: one owner for the state, one way to do the task, a stricter type.
   2. A lint rule, or a rule in `tools/guards.json`. The message names the function or file to use instead.
      For a wrong command, use a PreToolUse hook that exits with code 2 and names the right command.
   3. A test of what the user sees.
   4. One line in `CLAUDE.md` or a skill. Use this only when the choice needs judgment.
3. **Prove it.** Put the old mistake back. The check must fail. Remove it. The check must pass. Show both outputs.
4. **Pay for it.** Name one rule, doc line or skill that this check replaces, or that never fires, and propose to delete it.
5. **Ask.** Show the owner the check, the proof and the deletion before you commit.
