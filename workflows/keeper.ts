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

workflow(
  "keeper",
  { version: 1, payload: Tick, triggers: [every("30 minutes")], concurrency: 1, asks: { alert: "HQ is silent" } },
  Effect.fn(function* () {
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
      yield* title(result.alert);
      yield* ask("alert", { title: result.alert, choices: ["OK"], kind: "alert", data: { details: "" } });
      return result;
    }
    const names = Object.keys(result.problems);
    if (names.length === 0) return yield* skip("all good");
    yield* title(`Keeper: problem with ${names.join(", ")}`);
    return result;
  }),
);
