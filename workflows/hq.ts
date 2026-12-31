// HQ's workflows: hq-watch (every 30 minutes, no AI unless something changed), needs-you
// (the one way a question or a "done" note reaches Marek) and tidy (cleans old caches).
// Private data stays in ~/hq. Installed by `aistack setup workflows`.
import { execFile } from "node:child_process";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";

const { workflow, step, ask, skip, stop, title, every, daily, Tick } = T3;
const home = homedir();
const scripts = `${home}/mms-ai-stack/scripts`;
const env = { ...process.env, PATH: `${home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin` };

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
      run("python3", [`${scripts}/hq_watch.py`, "check"]).pipe(Effect.map((out) => JSON.parse(out).changed)),
    );
    if (changed.length > 0) {
      yield* title(`HQ: ${changed.length} changes`);
      yield* step(
        "wake-hq",
        { returns: Schema.Void },
        tellHq(`Watcher report. Use the hq skill, "When the watcher wakes you".\n- ${changed.join("\n- ")}`),
      );
    }
    yield* step("remember", { returns: Schema.Void }, run("python3", [`${scripts}/hq_watch.py`, "ack"]).pipe(Effect.asVoid));
    if (changed.length === 0) return yield* skip("nothing changed");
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
