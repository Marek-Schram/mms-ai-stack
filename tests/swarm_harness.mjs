// Runs the real workflows/swarm.ts with a small stand-in for T3 and Effect. Agents are played by the
// shell lines in the scenario, in real git worktrees. proof.py and git are the real ones.
// node swarm_harness.mjs <swarm.ts> <scenario.json>   prints {outcome, value, log, asked}
import { execFileSync } from "node:child_process";
import { readFileSync, mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [file, scenarioFile] = process.argv.slice(2);
const scenario = JSON.parse(readFileSync(scenarioFile, "utf8"));
const log = [];
const asked = [];
const names = new Set();

// --- Effect: a lazy promise that `yield*` can wait for.
const eff = (run) => ({ run, *[Symbol.iterator]() { return yield this; } });
const gen = (make) =>
  eff(async () => {
    const it = make();
    let r = it.next();
    while (!r.done) {
      let value;
      try {
        value = await r.value.run();
      } catch (e) {
        r = it.throw(e);
        continue;
      }
      r = it.next(value);
    }
    return r.value;
  });
class Stop extends Error {}
globalThis.Effect = {
  gen,
  fn: (f) => (...args) => gen(() => f(...args)),
  all: (list) => eff(() => Promise.all(list.map((e) => e.run()))),
  cached: (e) => eff(async () => { let once; return eff(() => (once ??= e.run())); }),
  sync: (f) => eff(async () => f()),
  tryPromise: ({ try: go }) => eff(() => go(new AbortController().signal)),
};
globalThis.Option = { isNone: (o) => o.none === true };
const any = () => ({});
globalThis.Schema = {
  String: {}, Number: {}, Boolean: {}, Struct: any, Array: any, optional: any, NullOr: any, fromJsonString: any,
  decodeUnknownOption: () => (text) => {
    try {
      const value = JSON.parse(text);
      return Array.isArray(value.runs) ? { value } : { none: true };
    } catch {
      return { none: true };
    }
  },
};

// --- T3
const claim = (name) => {
  if (names.has(name)) throw new Error(`two steps are named ${name}`);
  names.add(name);
};
const git = (cwd, ...args) => execFileSync("git", args, { cwd, encoding: "utf8" }).trim();
const threads = {};
let serial = 0;
const openThread = (options) => {
  const id = `t${++serial}`;
  const path = join(homedir(), "worktrees", id);
  const w = options.workspace;
  if (w.startFromOrigin) git(options.project, "fetch", "-q", "origin");
  git(options.project, "worktree", "add", "-q", "-b", `t3/${id}`, path, w.baseRef);
  mkdirSync(join(homedir(), "threads"), { recursive: true });
  writeFileSync(join(homedir(), "threads", id), JSON.stringify({ thread: { worktreePath: path } }));
  threads[id] = { path, environment: options.environment };
  return id;
};
const sh = (cwd, line) => execFileSync("sh", ["-c", line], { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });

const play = async (name, o) => {
  claim(name);
  if (name === "plan") return { outcome: "done", value: { parts: scenario.parts }, thread: { threadId: "plan" } };
  const id = o.thread ? o.thread.threadId : openThread(o);
  const { path, environment } = threads[id];
  log.push({ at: "start", name, thread: id, base: o.workspace?.baseRef, brief: o.brief });
  const thread = { threadId: id, ...(environment ? { environment } : {}) };
  const act = scenario.acts[name] ?? {};
  let value;
  if (name.startsWith("proof-")) {
    const line = o.brief.split("\n").find((l) => l.startsWith("python3 ~/"));
    value = { output: act.output ?? sh(path, line) };
  } else if (scenario.version === 1) {
    value = act;
  } else {
    if (act.do) sh(path, act.do);
    await new Promise((r) => setTimeout(r, act.wait ?? 20));
    value = { branch: git(path, "branch", "--show-current"), commit: act.claim ?? git(path, "rev-parse", "HEAD"), summary: act.summary ?? "all tests passed" };
  }
  log.push({ at: "end", name });
  return { outcome: "done", value, thread };
};
const agent = Object.assign((n, o) => eff(() => play(n, o)), { try: (n, o) => eff(() => play(n, o)) });

const pools = {};
const within = (pool, { limit }, inner) =>
  eff(async () => {
    const p = (pools[pool] ??= { busy: 0, most: 0, queue: [] });
    if (p.busy >= limit) await new Promise((go) => p.queue.push(go));
    else p.busy += 1;
    p.most = Math.max(p.most, p.busy);
    try {
      return await inner.run();
    } finally {
      const next = p.queue.shift();
      if (next) next();
      else p.busy -= 1;
    }
  });

const found = {};
globalThis.T3 = {
  workflow: (name, options, body) => (found[options.version] = { body, options }),
  agent,
  within,
  title: () => eff(async () => {}),
  stop: (reason) => eff(async () => { throw new Stop(reason); }),
  step: (name, _options, inner) => eff(async () => {
    claim(name);
    log.push({ at: "step", name });
    if (!scenario.interrupt?.includes(name)) return inner.run();
    // T3 does this to a running step when another part of the run wakes up: it stops and starts again.
    inner.run().catch(() => {});
    await new Promise((r) => setTimeout(r, 300));
    return inner.run();
  }),
  ask: (name, q) => eff(async () => {
    claim(name);
    asked.push({ name, ...q });
    const choice = scenario.answers?.shift();
    return choice ? { value: { choice } } : { none: true };
  }),
};

await import(pathToFileURL(file).href);
const result = { versions: Object.keys(found).map(Number) };
if (scenario.job) {
  const version = scenario.version ?? Math.max(...result.versions);
  try {
    result.value = await found[version].body(scenario.job, { id: "run1" }).run();
    result.outcome = "completed";
  } catch (e) {
    result.outcome = e instanceof Stop ? "stopped" : "paused";
    result.reason = e.message;
  }
  await found[version].options.onEnd?.(scenario.job, { id: "run1", outcome: result.outcome }).run();
  await new Promise((r) => setTimeout(r, scenario.linger ?? 0));
}
console.log(JSON.stringify({ ...result, log, asked, pools }));
process.exit(0);
