---
name: model-check
description: After a new AI model comes out, find the lines in Marek's skills and rules that it no longer needs. Use when he says a new model is out, asks to trim skills, or asks if his rules are still useful.
---

# Model check

Rules written for an old model cost tokens and can hold a new one back. Test before you cut. Propose only.

1. **List the text** the model loads: skills in `~/mms-ai-stack/skills`, the global rules files, and the repo's CLAUDE.md or AGENTS.md.
2. **Mark each rule line:**
   - `fact`: a path, command, limit or choice that is Marek's. A model cannot know it. Keep.
   - `safety`: no push, no spend, privacy, ask first. Keep, always. Do not test these by breaking them.
   - `coaching`: tells the model how to think, plan, format or be careful. Candidate.
3. **Test the candidates.** Pick up to 3 skills with the most coaching. In a throwaway worktree, for each:
   1. No `tests/evals/behavior/<skill>.json`? Write 3 or more cases first, from real past tasks with private facts taken out, and one
      where the behavior should not happen. At least one case must test the candidate lines. Commit them before any run.
   2. Remove the candidate lines. Run `scripts/skill_behavior.py --skill NAME --before origin/main --model NEW_MODEL`.
      It compares no skill, the cut version and the old one, at least 2 runs each. Exit code 2 is a failed run, not a result.
   3. Never change a case to get a result. The cases do not touch a line: that line is "not tested".
4. **Report one table:** line, file, kind, result with and without, and cut or keep. Then ask which cuts to make.
5. After his yes, cut on a branch, run `scripts/test.sh`, and note the model and date in the commit message.

No difference: cut it. Worse without it: keep it. Not tested: keep it and say "not tested".
