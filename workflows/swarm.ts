// swarm: a strong model splits a big job, builders work in their own worktrees, one agent joins the
// parts and runs the review gate. A part can wait for other parts (`blockedBy`) and then starts from
// their work. Every part and the joined result get 3 tries, then Marek is asked.
// A builder's word is not proof: scripts/proof.py runs the plan's test command on the exact commit.
// A small job goes to one builder. The result stays on a branch. Nothing is merged.
// Start: t3 workflow start swarm --key <name> --input '{"goal":"...","places":[{"project":"/path"}]}'
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, join } from "node:path";

const { workflow, step, agent, ask, stop, title, within } = T3;

const Place = Schema.Struct({
  project: Schema.String, // the folder or project id on that computer
  environment: Schema.optional(Schema.String), // a linked computer; leave out for this one
  name: Schema.optional(Schema.String),
});
const Job = Schema.Struct({
  goal: Schema.String,
  places: Schema.Array(Place),
  base: Schema.optional(Schema.String), // default origin/main
  planner: Schema.optional(Schema.String), // default Opus; claude-fable-5-2 also works
  builder: Schema.optional(Schema.String),
});
const Part = Schema.Struct({
  name: Schema.String,
  brief: Schema.String,
  test: Schema.String, // the command that decides, run from the top folder of the repo
  blockedBy: Schema.Array(Schema.String), // names of parts that must pass first
});
const Built = Schema.Struct({ branch: Schema.String, commit: Schema.String, summary: Schema.String });
// What proof.py prints.
const Proof = Schema.Struct({
  passed: Schema.Boolean,
  reason: Schema.String,
  commit: Schema.String,
  branch: Schema.String,
  clean: Schema.Boolean,
  startedAt: Schema.String,
  seconds: Schema.Number,
  runs: Schema.Array(
    Schema.Struct({
      command: Schema.String,
      exitCode: Schema.NullOr(Schema.Number),
      timedOut: Schema.Boolean,
      seconds: Schema.Number,
      tail: Schema.String,
    }),
  ),
});
const claude = (model: string, effort: string) => ({
  instanceId: "claudeAgent",
  model,
  options: [{ id: "effort", value: effort }],
});

const RULES = `Rules: work only in this worktree. Commit to its branch. Never push to main, merge, comment, post, deploy, spend money or use sudo.
Keep it clean: no copies of the repo, put temporary files in the worktree, and stop every server, daemon, simulator and emulator you started.
For a real phone, use the phone-lab skill first.`;
const MAX_PARTS = 4;
const PROOF_SECONDS = 3600;
const PROVEN = "proven: the workflow ran the tests itself on this commit";
const RELAYED = "relayed, not proven: the work is on another computer, so a second agent ran the tests and passed on the output";

const windows = process.platform === "win32";
const home = homedir();
const script = join(home, "mms-ai-stack", "scripts", "proof.py");
const venv = join(home, ".venvs", "aistack", windows ? "Scripts" : "bin", windows ? "python.exe" : "python");
const python = existsSync(venv) ? venv : windows ? "python" : "python3";
const extra = windows
  ? [join(home, ".t3", "bin")]
  : [`${home}/.local/bin`, `${home}/.t3/bin`, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"];
const pathName = Object.keys(process.env).find((k) => k.toUpperCase() === "PATH") ?? "PATH";
const env = { ...process.env, [pathName]: [...extra, process.env[pathName] ?? ""].join(delimiter) };

const call = (file: string, args: string[], seconds: number, signal: AbortSignal) =>
  new Promise<any>((done, fail) => {
    const options = { env, signal, timeout: seconds * 1000, maxBuffer: 1e8, windowsHide: true };
    execFile(file, args, options, (error, out, err) => {
      if (error) return fail(new Error(`${file}: ${(err || error.message).slice(-500)}`));
      try {
        done(JSON.parse(out));
      } catch {
        fail(new Error(`${file} did not print JSON: ${out.slice(-300)}`));
      }
    });
  });
// T3 stops and restarts a running step when another part of the same run wakes up. The tests must not
// start over then, so the step picks up the test run that is still going. `stopTests` ends them with the run.
const going = new Map<string, { result: Promise<any>; stop: AbortController }>();
const once = (key: string, start: (signal: AbortSignal) => Promise<any>) => {
  const known = going.get(key);
  if (known) return known.result;
  const stop = new AbortController();
  const result = start(stop.signal);
  going.set(key, { result, stop });
  result.catch(() => going.delete(key)); // a resumed run tries again
  return result;
};
const stopTests = (_job: unknown, end: { id: string }) =>
  Effect.sync(() => {
    for (const [key, { stop }] of going) {
      if (!key.startsWith(`${end.id}/`)) continue;
      stop.abort();
      going.delete(key);
    }
  });
const pack = (job: unknown) => Buffer.from(JSON.stringify(job)).toString("base64url");

/** Who waits for whom, as part numbers, or why this plan cannot run. */
const readPlan = (parts: readonly { name: string; test: string; blockedBy: readonly string[] }[]) => {
  const no = (problem: string) => ({ problem, blockers: [] as number[][], order: [] as number[] });
  const names = parts.map((p) => p.name.trim());
  if (parts.length === 0) return no("the plan has no parts");
  if (parts.length > MAX_PARTS) return no(`the plan has ${parts.length} parts, and ${MAX_PARTS} is the most`);
  const twice = names.find((n, i) => names.indexOf(n) !== i);
  if (twice !== undefined) return no(`two parts are named "${twice}"`);
  const blockers: number[][] = [];
  for (const [i, part] of parts.entries()) {
    if (!part.test.trim()) return no(`part "${names[i]}" has no test command`);
    const wanted = [...new Set(part.blockedBy.map((n) => n.trim()))];
    const unknown = wanted.find((n) => !names.includes(n));
    if (unknown !== undefined) return no(`part "${names[i]}" waits for "${unknown}", which is not in the plan`);
    if (wanted.includes(names[i])) return no(`part "${names[i]}" waits for itself`);
    blockers.push(wanted.map((n) => names.indexOf(n)));
  }
  const order: number[] = [];
  while (order.length < parts.length) {
    const next = parts.findIndex((_, i) => !order.includes(i) && blockers[i].every((b) => order.includes(b)));
    if (next < 0) {
      return no(`these parts wait for each other: ${names.filter((_, i) => !order.includes(i)).join(", ")}`);
    }
    order.push(next);
  }
  return { problem: "", blockers, order };
};

const body = Effect.fn(function* (job, run) {
  yield* title(`Swarm: ${job.goal.slice(0, 80)}`);
  const base = job.base ?? "origin/main";
  const workspace = { type: "worktree", baseRef: base, startFromOrigin: base.startsWith("origin/") };
  const first = job.places[0];
  if (!first) return yield* stop("give at least one place");
  const shared = job.places.length > 1; // then the places swap work through origin
  const branchOf = (i: number) => `swarm/${run.id}/${i + 1}`;
  const builder = job.builder ?? "claude-opus-5-6";

  const plan = yield* agent("plan", {
    project: first.project,
    environment: first.environment,
    model: claude(job.planner ?? "claude-opus-5-6", "high"),
    workspace,
    timeout: "45 minutes",
    title: "Swarm: plan",
    brief: `Plan this job. Change nothing.\n\nGoal: ${job.goal}\n\nRead the repo's CLAUDE.md or AGENTS.md first.
Return "parts". If one agent can do it in one sitting, return exactly 1 part. Otherwise return 2 to ${MAX_PARTS} parts that do not edit the same files. Each has:
- "name": short and different from the others.
- "brief": the goal, the files and what done means. Builders do not see each other or this chat.
- "test": the exact shell command that proves this part, run from the top folder of the repo. A script runs it in a fresh worktree and only exit code 0 counts, so it must set up what it needs (for example \`npm ci && npm test\`: installed packages and ignored files are not there), end by itself and leave no untracked files. The builder cannot change it.
- "blockedBy": names of the parts whose finished work this part needs, or []. It starts only after they pass, and starts from their work. Use it only for a real need: parts without it run side by side. No circles.`,
    returns: Schema.Struct({ parts: Schema.Array(Part) }),
  });
  const parts = plan.value.parts;
  const { problem, blockers, order } = readPlan(parts);
  if (problem) return yield* stop(problem);

  // Runs the tests on the reported commit. `local` is T3's own word on where the thread ran.
  const prove = (key: string, place: any, thread: any, commit: string, want: any) =>
    Effect.gen(function* () {
      const proofJob = { ...want, commit, name: `${run.id}/${key}`, timeout: PROOF_SECONDS };
      if (thread.environment === undefined) {
        // A failure here (no python, no worktree) is not the builder's fault, so it pauses the run.
        return yield* step(
          `proof-${key}`,
          { returns: Proof },
          Effect.tryPromise({
            try: () =>
              once(proofJob.name, async (signal) => {
                const seen = await call("t3", ["thread", "show", thread.threadId, "--json"], 60, signal);
                const repo = seen.thread?.worktreePath;
                if (!repo) throw new Error(`thread ${thread.threadId} has no worktree`);
                return await call(python, [script, pack({ ...proofJob, repo })], PROOF_SECONDS + 300, signal);
              }),
            catch: (error) => error as Error,
          }),
        );
      }
      const bad = (reason: string) => ({ passed: false, reason, commit: "", branch: "", clean: false, startedAt: "", seconds: 0, runs: [] });
      if (!/^[0-9a-f]{7,64}$/i.test(commit)) return bad(`"${commit}" is not a commit`);
      const relay = yield* agent.try(`proof-${key}`, {
        project: place.project,
        environment: place.environment,
        workspace: { type: "worktree", baseRef: commit, startFromOrigin: false },
        model: claude("claude-sonnet-5-6", "low"),
        timeout: "2 hours",
        title: "Swarm: run the tests",
        brief: `Run one script and return what it prints. Do not fix, edit or commit anything.
Run this from the top folder of this worktree (on Windows use python, and the same path in your home folder):
python3 ~/mms-ai-stack/scripts/proof.py ${pack({ ...proofJob, repo: "." })}
It can take up to an hour. Return the one line of JSON it printed as "output", exactly as it is. If it printed none, return the error. A failed test is a fine answer.`,
        returns: Schema.Struct({ output: Schema.String }),
      });
      if (relay.outcome !== "done") return bad(`the test agent failed: ${relay.reason}`);
      const read = Schema.decodeUnknownOption(Schema.fromJsonString(Proof))(relay.value.output.trim());
      if (Option.isNone(read)) return bad(`the test agent returned no record: ${relay.value.output.slice(-500)}`);
      const got = read.value;
      const ran = want.commands.every((c: string, i: number) => got.runs[i]?.command === c && got.runs[i]?.exitCode === 0);
      return got.passed && !(got.clean && ran && got.commit.startsWith(commit.toLowerCase()))
        ? bad("the record does not match the commit and the commands")
        : got;
    });

  // One piece of work: 3 tries with proof after each, then Marek decides.
  const work = (w: {
    key: string; name: string; place: any; workspace: any; brief: string; want: any; effort: string; limits: any; pool?: string;
  }) =>
    Effect.gen(function* () {
      const list = w.want.commands.map((c: string) => `- ${c}`).join("\n");
      let hint = "";
      for (let round = 1; ; round += 1) {
        let thread: unknown;
        let last = "";
        for (let attempt = 1; attempt <= 3; attempt += 1) {
          const key = `${w.key}-r${round}-t${attempt}`;
          const how = thread
            ? { thread }
            : {
                project: w.place.project,
                environment: w.place.environment,
                workspace: w.workspace,
                model: claude(builder, w.effort),
                title: `Swarm: ${w.name}`,
              };
          const brief = thread
            ? `This is not done: ${last}\nFind the cause, fix it, commit, and return the new commit. Try ${attempt} of 3.`
            : `${w.brief}\n${hint}\n${RULES}
A script decides if this is done, not your report. It checks that the commit you return is checked out here with no uncommitted or untracked files, and then runs these commands in a new, empty copy of that commit, without installed packages or ignored files:
${list}
Each must end with exit code 0. Run them yourself first. You cannot change them. If one is wrong, say why in "summary". Never weaken a test to pass.${
                w.want.pushed
                  ? `\nPush your commit to the branch ${w.want.pushed} on origin. You may force-push that branch, and no other.`
                  : ""
              }`;
          const go = Effect.gen(function* () {
            const tried = yield* agent.try(key, { ...how, ...w.limits, brief, returns: Built });
            if (tried.outcome !== "done") return { tried, proof: undefined };
            return { tried, proof: yield* prove(key, w.place, tried.thread, tried.value.commit.trim(), w.want) };
          });
          // The tests run inside the same place in the pool, so they count as that builder's load.
          const { tried, proof } = yield* w.pool ? within(w.pool, { limit: 2 }, go) : go;
          if (proof?.passed) {
            const local = tried.thread.environment === undefined;
            return {
              ...tried.value,
              commit: proof.commit,
              branch: w.want.pushed ?? (local ? proof.branch : tried.value.branch),
              proof: local ? PROVEN : RELAYED,
              tests: proof.runs.map((r) => `exit ${r.exitCode} in ${r.seconds}s: ${r.command}`),
              tail: proof.runs.at(-1)?.tail.slice(-1000) ?? "",
            };
          }
          last = proof
            ? `${proof.reason}\n${(proof.runs.at(-1)?.tail ?? "").slice(-1500)}\nThe builder said: ${tried.value.summary.slice(0, 500)}`
            : tried.reason;
          thread = tried.outcome === "done" ? tried.thread : undefined;
        }
        const answer = yield* ask(`stuck-${w.key}-r${round}`, {
          title: `Swarm part "${w.name}" failed 3 times. What now?`,
          choices: ["Try 3 more times", "Stop the swarm"],
          kind: "stuck",
          data: { lastResult: last },
        });
        if (Option.isNone(answer) || answer.value.choice !== "Try 3 more times") {
          return yield* stop(`part ${w.name} failed 3 times`);
        }
        hint = `An earlier try failed: ${last}\nMarek's note: ${answer.value.reason ?? "none"}`;
      }
    });

  // All parts below i. Their tests run again on i, so a bad merge cannot hide.
  const under = (i: number): number[] => [...new Set(blockers[i].flatMap((b) => [...under(b), b]))];
  const tests = (list: number[]) => [...new Set(list.map((i) => parts[i].test.trim()))];
  const placeOf = (i: number) => job.places[i % job.places.length];
  const samePlace = (a: any, b: any) => a.project === b.project && a.environment === b.environment;

  const build = (i: number, ready: Record<number, any>) =>
    Effect.gen(function* () {
      const part = parts[i];
      const place = placeOf(i);
      const done = yield* Effect.all(blockers[i].map((b) => ready[b]), { concurrency: "unbounded" });
      // A blocker that is already inside another blocker needs no merge of its own.
      const tips = blockers[i].map((b, n) => ({ b, commit: done[n].commit })).filter(({ b }) => !blockers[i].some((o) => under(o).includes(b)));
      const [start, ...others] = tips;
      const near = start && samePlace(place, placeOf(start.b));
      const from = !start
        ? workspace
        : near
          ? { type: "worktree", baseRef: start.commit, startFromOrigin: false }
          : { type: "worktree", baseRef: `origin/${branchOf(start.b)}`, startFromOrigin: true };
      const merges = others.map(
        (t) => `- ${shared ? `git fetch origin ${branchOf(t.b)} && ` : ""}git merge ${t.commit} (part "${parts[t.b].name}")`,
      );
      const need = start ? `\nThis worktree starts from the finished work of: ${under(i).filter((b) => b === start.b || under(start.b).includes(b)).map((b) => parts[b].name).join(", ")}.` : "";
      const merge = merges.length
        ? `\nYour part also needs this work. Merge it first, with real merge commits:\n${merges.join("\n")}\nFix conflicts so that every part still does its job.`
        : "";
      return yield* work({
        key: `build-${i + 1}`,
        name: part.name,
        place,
        workspace: from,
        brief: `Build part ${i + 1} of ${parts.length}: ${part.name}\n\n${part.brief}\n\nWhole goal, for context: ${job.goal}${need}${merge}\nWrite or update a test that fails without your change.`,
        want: {
          commands: tests([...under(i), i]),
          contains: tips.map((t) => t.commit),
          ...(shared ? { pushed: branchOf(i) } : {}),
        },
        effort: "medium",
        limits: { timeout: "2 hours" },
        pool: `builders-${place.environment ?? "here"}`,
      });
    });

  // Each part runs once, however many parts wait for it.
  const ready: Record<number, any> = {};
  for (const i of order) ready[i] = yield* Effect.cached(build(i, ready));
  const built = yield* Effect.all(parts.map((_, i) => ready[i]), { concurrency: "unbounded" });

  const list = built.map((b, i) => `- ${parts[i].name}: branch ${b.branch}, commit ${b.commit}`);
  const joined = yield* work({
    key: "join",
    name: "join and review",
    place: first,
    workspace,
    brief: `Join these finished parts on this worktree's branch, then run the review gate.\n\nGoal: ${job.goal}\n${list.join("\n")}
1. ${shared ? "Fetch those branches from origin. " : ""}Merge each commit into this worktree's branch, with real merge commits. Fix conflicts so that every part still does its job.
2. Run every test command listed below here.
3. Use the review-gate skill (it may be named aistack-review-gate) on the whole change against ${base}. The Goal above is the original request. Report missing and extra points too.
Put the review result in "summary". If you change code after the review, review that change too.`,
    want: { commands: tests(order), contains: built.map((b) => b.commit) },
    effort: "high",
    limits: { timeout: "4 hours", quiet: "45 minutes" },
  });
  return {
    ...joined,
    parts: built.map((b, i) => ({ name: parts[i].name, branch: b.branch, commit: b.commit, proof: b.proof, tests: b.tests })),
  };
});

// Version 1 stays registered, unchanged, until its open runs end: a run replays the body it started
// with. Delete it when `t3 workflow list` shows no open run from before version 2.
const BuiltV1 = Schema.Struct({
  passed: Schema.Boolean,
  branch: Schema.String,
  commit: Schema.String,
  testCommand: Schema.String,
  testResult: Schema.String,
  summary: Schema.String,
});
const bodyV1 = Effect.fn(function* (job, run) {
  yield* title(`Swarm: ${job.goal.slice(0, 80)}`);
  const base = job.base ?? "origin/main";
  const workspace = { type: "worktree", baseRef: base, startFromOrigin: base.startsWith("origin/") };
  const home = job.places[0];
  if (!home) return yield* stop("give at least one place");
  const shared = job.places.length > 1;

  const plan = yield* agent("plan", {
    project: home.project,
    environment: home.environment,
    model: claude(job.planner ?? "claude-opus-5-6", "high"),
    workspace,
    timeout: "45 minutes",
    title: "Swarm: plan",
    brief: `Plan this job. Change nothing.\n\nGoal: ${job.goal}\n\nRead the repo's CLAUDE.md or AGENTS.md first.
Return "parts". If one agent can do it in one sitting, return exactly 1 part. Otherwise return 2 to 4 parts that do not edit the same files, each with a full brief: the goal, the files, what done means, and the exact test command.
Builders do not see each other or this chat.`,
    returns: Schema.Struct({ parts: Schema.Array(Schema.Struct({ name: Schema.String, brief: Schema.String })) }),
  });
  const parts = plan.value.parts.slice(0, 4);
  if (parts.length === 0) return yield* stop("the plan has no parts");

  const build = (part: { name: string; brief: string }, i: number) =>
    Effect.gen(function* () {
      const place = job.places[i % job.places.length];
      let round = 0;
      let hint = "";
      while (true) {
        round += 1;
        let thread: unknown;
        let last = "";
        for (let attempt = 1; attempt <= 3; attempt += 1) {
          const brief = thread
            ? `The tests did not pass: ${last}\nFind the cause, fix it, and run the test command again. Try ${attempt} of 3.`
            : `Build part ${i + 1} of ${parts.length}: ${part.name}\n\n${part.brief}\n\nWhole goal, for context: ${job.goal}\n${hint}\n${RULES}
Write or update a test that fails without your change. Run the test command. Set "passed" only if it really ran and passed. Quote its last lines in "testResult".${
                shared ? `\nPush your commit to the branch swarm/${run.id}/${i + 1} on origin and return that name.` : ""
              }`;
          const options = thread
            ? { thread }
            : {
                project: place.project,
                environment: place.environment,
                workspace,
                model: claude(job.builder ?? "claude-opus-5-6", "medium"),
                title: `Swarm: ${part.name}`,
              };
          const tried = yield* within(
            `builders-${place.environment ?? "here"}`,
            { limit: 2 },
            agent.try(`build-${i + 1}-r${round}-t${attempt}`, { ...options, brief, returns: BuiltV1, timeout: "2 hours" }),
          );
          if (tried.outcome === "done" && tried.value.passed) return tried.value;
          last = tried.outcome === "done" ? tried.value.testResult.slice(-1500) : tried.reason;
          thread = tried.outcome === "done" ? tried.thread : undefined;
        }
        const answer = yield* ask(`stuck-${i + 1}-r${round}`, {
          title: `Swarm part "${part.name}" failed 3 times. What now?`,
          choices: ["Try 3 more times", "Stop the swarm"],
          kind: "stuck",
          data: { lastResult: last },
        });
        if (Option.isNone(answer) || answer.value.choice !== "Try 3 more times") {
          return yield* stop(`part ${part.name} failed 3 times`);
        }
        hint = `An earlier try failed: ${last}\nMarek's note: ${answer.value.reason ?? "none"}`;
      }
    });

  const built = yield* Effect.all(parts.map(build), { concurrency: "unbounded" });
  const list = built.map((b, i) => `- ${parts[i].name}: branch ${b.branch}, commit ${b.commit}, tests: ${b.testCommand}`);
  const done = yield* agent("join-and-review", {
    project: home.project,
    environment: home.environment,
    model: claude(job.builder ?? "claude-opus-5-6", "high"),
    workspace,
    timeout: "4 hours",
    quiet: "45 minutes",
    title: "Swarm: join and review",
    brief: `Join these finished parts on this worktree's branch, then run the review gate.\n\nGoal: ${job.goal}\n${list.join("\n")}\n${RULES}
1. ${shared ? "Fetch origin. " : ""}Merge each commit into this worktree's branch. Fix conflicts so that both parts still do their job.
2. Run every part's test command again here.
3. Use the review-gate skill (it may be named aistack-review-gate) on the whole change against ${base}. The Goal above is the original request. Report missing and extra points too.
Set "passed" only if all tests ran and passed after the last fix. Put the review result in "summary".`,
    returns: BuiltV1,
  });
  return done.value;
});

const asks = { stuck: "A part is stuck" };
workflow("swarm", { version: 1, payload: Job, asks }, bodyV1);
workflow("swarm", { version: 2, payload: Job, asks, onEnd: stopTests }, body);
