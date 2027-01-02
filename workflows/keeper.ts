// keeper: every 30 minutes on every computer. Syncs the second brain, updates mms-ai-stack and
// its skills, checks both and leaves a status that HQ reads. No AI. See scripts/keeper.py.
// Installed by `aistack setup workflows`.
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, join } from "node:path";

const { workflow, step, ask, title, skip, every, Tick } = T3;
const home = homedir();
const windows = process.platform === "win32";
const script = join(home, "mms-ai-stack", "scripts", "keeper.py");
const venv = join(home, ".venvs", "aistack", windows ? "Scripts" : "bin", windows ? "python.exe" : "python");
const python = existsSync(venv) ? venv : windows ? "python" : "python3";
const extra = windows
  ? [join(home, ".t3", "bin")]
  : [`${home}/.local/bin`, `${home}/.t3/bin`, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"];
const pathName = Object.keys(process.env).find((k) => k.toUpperCase() === "PATH") ?? "PATH";
const env = { ...process.env, [pathName]: [...extra, process.env[pathName] ?? ""].join(delimiter) };

const Result = Schema.Struct({
  problems: Schema.Record(Schema.String, Schema.String),
  done: Schema.Record(Schema.String, Schema.String),
  alert: Schema.String,
});

const body = Effect.fn(function* (_tick, self) {
  const result = yield* step(
    "run",
    { returns: Result },
    Effect.tryPromise({
      try: () =>
        new Promise<unknown>((done, fail) => {
          execFile(python, [script, "run"], { env, timeout: 900_000, windowsHide: true }, (error, out, err) =>
            error ? fail(new Error(`keeper: ${(err || error.message).slice(-500)}`)) : done(JSON.parse(out)),
          );
        }),
      catch: (error) => error as Error,
    }),
  );
  if (result.alert) {
    // A question of its own: an unanswered one here would hold back every later keeper run.
    yield* title(result.alert);
    yield* step(
      "tell-marek",
      { returns: Schema.Void },
      Effect.tryPromise({
        try: () =>
          new Promise<void>((done, fail) => {
            const args = ["workflow", "start", "keeper-alert", "--key", `alert-${self.id}`, "--input", JSON.stringify({ text: result.alert })];
            execFile("t3", args, { env, timeout: 60_000 }, (error, _out, err) =>
              error ? fail(new Error(`t3: ${(err || error.message).slice(-500)}`)) : done(),
            );
          }),
        catch: (error) => error as Error,
      }),
    );
    return result;
  }
  const names = Object.keys(result.problems);
  if (names.length === 0) return yield* skip("all good");
  yield* title(`Keeper: problem with ${names.join(", ")}`);
  return result;
});

// Version 1 stays registered: a keeper run installs this file while it is itself a version 1 run.
workflow("keeper", { version: 1, payload: Tick, concurrency: 1 }, body);
workflow("keeper", { version: 2, payload: Tick, triggers: [every("30 minutes")], concurrency: 1 }, body);

// HQ's phone alert must name a chat that waits on any computer, sooner than the keeper's 30 minutes.
workflow(
  "waiting",
  { version: 1, payload: Tick, triggers: [every("5 minutes")], concurrency: 1 },
  Effect.fn(function* () {
    const result = yield* step(
      "report",
      { returns: Schema.String },
      Effect.tryPromise({
        try: () =>
          new Promise<string>((done) => {
            // A miss is not worth a stopped run: the next one is in 5 minutes, and the keeper reports a long gap.
            execFile(python, [join(home, "mms-ai-stack", "scripts", "waiting.py"), "report"], { env, timeout: 170_000, windowsHide: true }, (error, out) =>
              done(error ? "missed" : JSON.parse(out).result),
            );
          }),
        catch: (error) => error as Error,
      }),
    );
    if (result !== "told HQ") return yield* skip(result);
    yield* title("Told HQ which chats wait");
  }),
);

workflow(
  "keeper-alert",
  { version: 1, payload: Schema.Struct({ text: Schema.String }), asks: { alert: "HQ is silent" } },
  Effect.fn(function* ({ text }) {
    yield* title(text);
    yield* ask("alert", { title: text, choices: ["OK"], kind: "alert", data: { details: "" } });
  }),
);
