# One place: HQ and what runs under it

You talk to one T3 Code chat, HQ. It runs on the Mac mini. Agents do the work on every computer.

| Part | What it does | Where |
|---|---|---|
| HQ | Knows each project, sends work, keeps it going, gives you one line per project | `skills/hq`, private data in `~/hq` |
| Board | One page with your open decisions, then each project: what you asked and what happened. The buttons answer HQ. No AI | http://127.0.0.1:4747 on the Mac mini, `board/`, `scripts/hq_board.py`, `scripts/board_data.py` |
| Talk and draw | Record your screen and voice, freeze the picture, draw on it. HQ gets the marked pictures with your words | http://127.0.0.1:4747/talk on the Mac mini, `board/talk.html`, `scripts/talk.py` |
| Phone app | The board on your Android phone, and an alert when a decision or a chat on any computer waits for you | `android/`, `scripts/waiting.py`, `docs/phone-app.md` |
| Watcher | Looks for changes every 30 minutes with a plain script. Wakes HQ only if something changed, or if an active project was quiet for 3 hours. With other news it may add one finished chat a day to learn from, and once a week per project an app map to check (GitHub projects only, judged by file names) | `workflows/hq.ts`, `scripts/hq_watch.py`, `scripts/hq_review.py` |
| Needs you | The only alerts: a decision, a blocker, a finished project | `needs-you` in `workflows/hq.ts` |
| Swarm | Splits a big job. A part can wait for another part and then starts from its work. 2 builders at most per computer, 3 tries, then asks you. A script runs the tests on a fresh copy of the exact commit, so a builder cannot just say they passed. Work on another computer is marked "relayed, not proven". Ends with the review gate | `workflows/swarm.ts`, `scripts/proof.py` |
| Review gate | Tests, then Gemini attacks, Codex for risky parts, fixes only what a test proves | `skills/review-gate` |
| Spare queue | Uses weekly Claude usage that would be lost. Off until you say "queue on" | `workflows/spare-queue.ts`, `scripts/spare_queue.py` |
| Phone lab | Agents install, tap and test on the test phones. One agent per phone | `skills/phone-lab`, `scripts/phone_lock.py` |
| Keeper | On every computer, every 30 minutes: syncs the second brain, updates this repo and its skills, checks both, and leaves a status for HQ. Once a week it checks the notes. It also says when a skill or plugin that is not ours changed | `workflows/keeper.ts`, `scripts/keeper.py` |
| Health | Tells you once when the watcher, sync, update or brain search stops on any computer | `health` in `workflows/hq.ts`, `scripts/health.py` |
| Server watch | Asks each DNS server a question every 5 minutes, and reads the home server's own check. Tells you once per outage, after 2 misses | `server-watch` in `workflows/hq.ts`, `scripts/server_watch.py` |
| DNS mirror | Copies Pi-hole's rules to the second DNS server on this Mac every day | `dns-mirror` in `workflows/hq.ts`, `scripts/dns_mirror.py` |
| Tidy | Cleans old rebuildable caches every night. Lists big items and asks | `skills/tidy`, `scripts/tidy.py` |
| code-map, adopt, model-check | A diagram per app part. Judge a link before you add it. Trim skills after a new model | `skills/` |

## Private files in ~/hq (never in this repo)
- `projects.json`: `localEnvironmentId`, `hqThreadId` and `projects`. The fields are in `skills/hq/SKILL.md`.
- `requests.json`: what you asked for and its state, written by HQ and shown on the board. The fields are in `skills/hq/SKILL.md`.
- `queue.json`: `{"tasks": [{"id", "title", "brief", "project", "auto_ok": true, "status": "ready"}]}`. Optional: `environment`, `base`.
- `servers.json`: `{"home server": {"ip": "its Tailscale address", "report": ["ssh", ...]}, "second": "address"}`, for the server watch and the DNS mirror. `report` is optional.
- `phones.json`: each test phone, its id and the computer it is plugged into.
- `projects.json` can also hold `"computers": {"zenbook": 72}`: hours a computer may be silent before you are told.
- `recordings/`: what you recorded with Talk and draw.
- `state/`: what the watcher saw last, and what you answered on the board.

## The board
- It starts by itself: the `board` workflow in `workflows/hq.ts` looks every 5 minutes and starts it when it is not there, also after a restart or an update. No system startup item. T3 Code must be open.
- The buttons reach an agent with full access. So it listens on this computer only (it can also be opened to your own Tailscale devices, see below and `docs/phone-app.md`), takes writes only from its own page, and needs a secret that changes with every start.
- An answer waits 5 seconds, so you can undo it. Start it by hand: `~/.venvs/aistack/bin/python ~/mms-ai-stack/scripts/hq_board.py ensure`.

## Talk and draw
- Use Chrome, Edge or Brave: a small window stays on top with the Freeze button. In Firefox and Safari you go back to the page to freeze. The T3 Code browser cannot share a screen.
- The F key freezes only after you click the small window or the page. A web page cannot hear keys while you are in another app.
- Pick one window or tab. With the whole screen, the page itself shows up in your pictures.
- Everything stays in `~/hq/recordings/<date>/`: the video, each marked picture, each piece of voice and the message that was sent. Nothing deletes it. The video takes about 11 MB a minute, and recording stops saving when under 3 GB is free. "Leave out" keeps a picture out of the message, not off the disk.
- The Handy app on the Mac writes the words, with the speech model you picked there. No sound leaves the computer. Without Handy the voice is kept, and HQ gets its path.
- HQ gets every message. Picking a project tells HQ what it is about.
- **Other computers:** open the address that `python scripts/hq_board.py share` prints, in Chrome, Edge or Brave, with Tailscale on. It is private to your Tailscale network. The home network and the internet cannot reach it.
- `share` uses `tailscale serve` for https and keeps the address and your Tailscale user in `~/hq/board.json`. The board lets in that one user only, and still asks for the page's own address and its token. It refuses other users, shared or tagged computers, and Funnel. `share` itself stops if Funnel is on.
- Your other computers get Talk and draw only, until you run `share all`: then your own Tailscale user gets the whole board. Recordings are kept on the Mac mini.
- `python scripts/hq_board.py unshare` closes it. Tailscale keeps the setting after a restart.

## How the keeper stays safe
- **Brain:** edits are saved 2 minutes after the last change, joined with GitHub and sent. The same lines changed on two computers: nothing is merged, both versions stay, and you are told. New lines in the inbox and the decision log are kept from both sides.
- It stops and tells you when a new line looks like a secret, or when more than 10 notes were deleted.
- **Update:** only a clean copy on `main` moves, only forward, and only after the new version passes its own tests in a separate folder. If it does not install, the old version comes back. A bad version is skipped until a newer one comes.
- **Undo an update:** `python3 ~/mms-ai-stack/scripts/keeper.py rollback`.
- A skill copy that was edited by hand is left alone and reported.
- **Brain check:** once a week, only on the Mac mini, because the local model runs there. It runs `aistack brain check` and then asks the local model which lines may contradict each other. Each week it asks about the next 40 similar pairs, so it can miss some. Note text goes to the local model only. If that is off, the status says "not checked" and it tries again 6 hours later. It changes no note. HQ sees counts only; `aistack brain check --contradictions` on the Mac mini names the files and lines.
- **Skills and plugins that are not ours:** it keeps a hash of each from the first time it saw it, in its private data folder. When one changes, the status names it with the old and new hash. This notices a change after it happened. It does not stop it, judge it or put it back, and a normal update looks the same as a bad one. It covers the skill folders of Hermes, Claude Code and `~/.agents`, and Claude Code plugins. It does not cover Codex plugins.
- **Accept a change:** `python3 ~/mms-ai-stack/scripts/keeper.py accept <name>`, or `accept all`, on that computer.
- **Status:** one file on the branch `status/<computer>` of your private brain repo. It holds chat titles, free disk space, problems, the brain check counts, and names of changed skills and plugins. Nothing goes to this public repo.
- The Mac mini notices when another computer goes silent. The Surface notices when the Mac mini does.

## When the queue runs
- Last 36 hours before the weekly reset: while 5% or more is left.
- After half of the week: while use is 15 points or more behind an even pace.
- Never with under 25% of the 5-hour session left, an old reading, or 3 results waiting for you.

## Limits
- The watcher sees chats on all computers, for the projects in `projects.json`. Other computers report every 30 minutes, so their news can be that late. T3 Code's command line cannot list projects, so a chat in a project HQ does not know stays unseen until HQ adds the project.
- T3 Code refreshes the usage reading. If it is over 6 hours old, the queue waits.
- iPhones ask for a person after a restart. See "Needs his hands" in the phone-lab skill.
