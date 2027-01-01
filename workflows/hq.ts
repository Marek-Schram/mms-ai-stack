// HQ's workflows: hq-watch (every 30 minutes, no AI unless something changed), needs-you
// (the one way a question or a "done" note reaches Marek), health (tells him once when a part of
// the setup stops working), server-watch (tells him when a DNS server is down), dns-mirror
// (copies Pi-hole's rules to the second DNS server), board (keeps the HQ page running, also
// after a restart) and tidy (cleans old caches).
// Private data stays in ~/hq. Installed by `aistack setup workflows`.
import { execFile } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";

const { workflow, step, ask, skip, stop, title, every, daily, Tick } = T3;
const home = homedir();
const scripts = `${home}/mms-ai-stack/scripts`;
const env = { ...process.env, PATH: `${home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin` };

const venv = `${home}/.venvs/aistack/bin/python`;
const python = existsSync(venv) ? venv : "python3"; // macOS ships a Python that is too old

const run = (cmd: string, args: string[]) =>
  Effect.tryPromise({
    try: () =>
      new Promise<string>((done, fail) => {
        execFile(cmd, args, { env, timeout: 170_000, maxBuffer: 8_000_000 }, (error, out, err) =>
          error ? fail(new Error(`${cmd}: ${(err || error.message).slice(0, 500)}`)) : done(out),
        );
      }),
    catch: (error) => error as Error,
  });

const tellHq = (message: string) =>
  Effect.suspend(() => {
    const { hqThreadId } = JSON.parse(readFileSync(`${home}/hq/projects.json`, "utf8"));
    if (!hqThreadId) return Effect.fail(new Error("no hqThreadId in ~/hq/projects.json"));
    return run("t3", ["thread", "send", hqThreadId, message]);
  }).pipe(Effect.asVoid);

workflow(
  "hq-watch",
  { version: 1, payload: Tick, triggers: [every("30 minutes")], concurrency: 1 },
  Effect.fn(function* () {
    const changed = yield* step(
      "look",
      { returns: Schema.Array(Schema.String) },
      run(python, [`${scripts}/hq_watch.py`, "check"]).pipe(Effect.map((out) => JSON.parse(out).changed)),
    );
    if (changed.length > 0) {
      yield* title(`HQ: ${changed.length} changes`);
      yield* step(
        "wake-hq",
        { returns: Schema.Void },
        tellHq(`Watcher report. Use the hq skill, "When the watcher wakes you".\n- ${changed.join("\n- ")}`),
      );
    }
    yield* step("remember", { returns: Schema.Void }, run(python, [`${scripts}/hq_watch.py`, "ack"]).pipe(Effect.asVoid));
    if (changed.length === 0) return yield* skip("nothing changed");
  }),
);

workflow(
  "health",
  { version: 1, payload: Tick, triggers: [every("1 hour")], concurrency: 1 },
  Effect.fn(function* (_tick, self) {
    const alerts = yield* step(
      "check",
      { returns: Schema.Array(Schema.String) },
      run(python, [`${scripts}/health.py`, "check"]).pipe(Effect.map((out) => JSON.parse(out).alerts)),
    );
    if (alerts.length === 0) return yield* skip("nothing new");
    yield* title(`Health: ${alerts.length} new problems`);
    const input = {
      project: "AI system",
      question: alerts.length === 1 ? alerts[0] : `${alerts.length} parts of the setup stopped working`,
      choices: ["HQ, fix it", "I will look"],
      details: alerts.join("\n"),
    };
    yield* step(
      "tell-marek",
      { returns: Schema.Void },
      run("t3", ["workflow", "start", "needs-you", "--key", `health-${self.id}`, "--input", JSON.stringify(input)]).pipe(
        Effect.asVoid,
      ),
    );
    yield* step("remember", { returns: Schema.Void }, run(python, [`${scripts}/health.py`, "ack"]).pipe(Effect.asVoid));
  }),
);

workflow(
  "server-watch",
  { version: 1, payload: Tick, triggers: [every("5 minutes")], concurrency: 1 },
  Effect.fn(function* (_tick, self) {
    const alerts = yield* step(
      "check",
      { returns: Schema.Array(Schema.String) },
      run(python, [`${scripts}/server_watch.py`, "check"]).pipe(Effect.map((out) => JSON.parse(out).alerts)),
    );
    if (alerts.length === 0) return yield* skip("nothing new");
    yield* title(alerts[0]);
    const input = {
      project: "AI system",
      question: alerts.join(". "),
      choices: ["OK, I will look"],
      details: "Devices can lose internet while a DNS server is down. docs/machines/server.md says what to do. You get one alert per outage.",
    };
    yield* step(
      "tell-marek",
      { returns: Schema.Void },
      run("t3", ["workflow", "start", "needs-you", "--key", `server-${self.id}`, "--input", JSON.stringify(input)]).pipe(
        Effect.asVoid,
      ),
    );
    yield* step("remember", { returns: Schema.Void }, run(python, [`${scripts}/server_watch.py`, "ack"]).pipe(Effect.asVoid));
  }),
);

workflow(
  "dns-mirror",
  { version: 1, payload: Tick, triggers: [every("24 hours")], concurrency: 1 },
  Effect.fn(function* () {
    yield* step("copy", { returns: Schema.String }, run(python, [`${scripts}/dns_mirror.py`]));
  }),
);

workflow(
  "board",
  { version: 1, payload: Tick, triggers: [every("5 minutes")], concurrency: 1 },
  Effect.fn(function* () {
    const state = yield* step(
      "ensure",
      { returns: Schema.String },
      run(python, [`${scripts}/hq_board.py`, "ensure"]).pipe(Effect.map((out) => JSON.parse(out).board)),
    );
    if (state === "running") return yield* skip("already running");
    yield* title("HQ board started");
  }),
);

workflow(
  "needs-you",
  {
    version: 1,
    payload: Schema.Struct({
      project: Schema.String,
      question: Schema.String,
      choices: Schema.Array(Schema.String),
      details: Schema.optional(Schema.String),
    }),
    asks: { decision: "Your decision" },
  },
  Effect.fn(function* (payload) {
    yield* title(`${payload.project}: ${payload.question}`);
    const answer = yield* ask("answer", {
      title: `${payload.project}: ${payload.question}`,
      choices: payload.choices,
      kind: "decision",
      data: { details: payload.details ?? "" },
    });
    if (Option.isNone(answer)) return yield* stop("no answer");
    const { choice, reason } = answer.value;
    yield* step(
      "tell-hq",
      { returns: Schema.Void },
      tellHq(`Marek answered. ${payload.project}: ${payload.question}\nAnswer: ${choice}${reason ? `\nNote: ${reason}` : ""}`),
    );
    return { choice };
  }),
);

workflow(
  "tidy",
  { version: 1, payload: Tick, triggers: [daily("04:30")], concurrency: 1 },
  Effect.fn(function* () {
    const cleaned = yield* step("clean", { returns: Schema.String }, run("python3", [`${scripts}/tidy.py`, "clean"]));
    return { cleaned };
  }),
);
