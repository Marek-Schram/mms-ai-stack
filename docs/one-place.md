# One place: HQ and what runs under it

You talk to one T3 Code chat, HQ. It runs on the Mac mini. Agents do the work on every computer.

| Part | What it does | Where |
|---|---|---|
| HQ | Knows each project, sends work, keeps it going, gives you one line per project | `skills/hq`, private data in `~/hq` |
| Watcher | Looks for changes every 30 minutes with a plain script. Wakes HQ only if something changed, or if an active project was quiet for 3 hours | `workflows/hq.ts`, `scripts/hq_watch.py` |
| Needs you | The only alerts: a decision, a blocker, a finished project | `needs-you` in `workflows/hq.ts` |
| Swarm | Splits a big job, 2 builders at most per computer, 3 tries, then asks you. Ends with the review gate | `workflows/swarm.ts` |
| Review gate | Tests, then Gemini attacks, Codex for risky parts, fixes only what a test proves | `skills/review-gate` |
| Spare queue | Uses weekly Claude usage that would be lost. Off until you say "queue on" | `workflows/spare-queue.ts`, `scripts/spare_queue.py` |
| Phone lab | Agents install, tap and test on the test phones. One agent per phone | `skills/phone-lab`, `scripts/phone_lock.py` |
| Tidy | Cleans old rebuildable caches every night. Lists big items and asks | `skills/tidy`, `scripts/tidy.py` |
| code-map, adopt, model-check | A diagram per app part. Judge a link before you add it. Trim skills after a new model | `skills/` |

## Private files in ~/hq (never in this repo)
- `projects.json`: `localEnvironmentId`, `hqThreadId` and `projects`. The fields are in `skills/hq/SKILL.md`.
- `queue.json`: `{"tasks": [{"id", "title", "brief", "project", "auto_ok": true, "status": "ready"}]}`. Optional: `environment`, `base`.
- `phones.json`: each test phone, its id and the computer it is plugged into.
- `state/`: what the watcher saw last.

## When the queue runs
- Last 36 hours before the weekly reset: while 5% or more is left.
- After half of the week: while use is 15 points or more behind an even pace.
- Never with under 25% of the 5-hour session left, an old reading, or 3 results waiting for you.

## Limits
- The watcher sees chats on the Mac mini, and pull requests and main branches on GitHub. Chats that you start by hand on another computer show up when HQ next looks. Work that HQ starts there wakes HQ by itself.
- T3 Code refreshes the usage reading. If it is over 6 hours old, the queue waits.
- iPhones ask for a person after a restart. See "Needs his hands" in the phone-lab skill.
