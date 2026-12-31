// spare-queue: every hour, use spare weekly Claude usage on one task Marek marked auto-ok.
// Off until he says "queue on": t3 workflow store set spare-queue/on true
// The rules and the queue file are in scripts/spare_queue.py and ~/hq/queue.json.
import { execFile } from "node:child_process";
import { homedir } from "node:os";

const { workflow, step, agent, ask, skip, title, every, store, Tick } = T3;
const home = homedir();
const script = `${home}/mms-ai-stack/scripts/spare_queue.py`;
const env = { ...process.env, PATH: `${home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin` };

const queue = (...args: string[]) =>
  Effect.tryPromise({
    try: () =>
      new Promise<string>((done, fail) => {
        execFile("python3", [script, ...args], { env, timeout: 90_000 }, (error, out, err) =>
          error ? fail(new Error((err || error.message).slice(0, 500))) : done(out),
        );
      }),
    catch: (error) => error as Error,
  });

const Task = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  brief: Schema.String,
  project: Schema.String,
  environment: Schema.optional(Schema.String),
  base: Schema.optional(Schema.String),
});

workflow(
  "spare-queue",
  { version: 1, payload: Tick, triggers: [every("1 hour")], asks: { result: "Result to look at" } },
  Effect.fn(function* () {
    const picked = yield* step(
      "pick",
      { returns: Schema.Struct({ run: Schema.Boolean, why: Schema.String, task: Schema.optional(Task) }) },
      Effect.gen(function* () {
        const on = yield* store.entry("spare-queue/on", Schema.Boolean).get;
        if (Option.isNone(on) || !on.value) return { run: false, why: "the queue is off" };
        return JSON.parse(yield* queue("claim"));
      }),
    );
    if (!picked.run || !picked.task) return yield* skip(picked.why);
    const task = picked.task;
    yield* title(`Spare queue: ${task.title}`);
    const base = task.base ?? "origin/main";
    const result = yield* agent.try("work", {
      project: task.project,
      environment: task.environment,
      workspace: { type: "worktree", baseRef: base, startFromOrigin: base.startsWith("origin/") },
      title: `Queue: ${task.title}`,
      timeout: "3 hours",
      brief: `${task.brief}

Work only in this worktree and commit to its branch. Never push, merge, comment, post, deploy, spend money or use sudo.
Run the tests, then the review-gate skill (it may be named aistack-review-gate). Stop every process you started.`,
      returns: Schema.Struct({ branch: Schema.String, summary: Schema.String, testsPassed: Schema.Boolean }),
    });
    const note =
      result.outcome === "done"
        ? `${result.value.branch}: ${result.value.summary}${result.value.testsPassed ? "" : " TESTS DID NOT PASS."}`
        : `Failed: ${result.reason}`;
    yield* step("save", { returns: Schema.Void }, queue("finish", task.id, "waiting", note.slice(0, 1500)).pipe(Effect.asVoid));
    const answer = yield* ask("look", {
      title: `Queue result: ${task.title}`,
      choices: ["Keep it", "Run it again", "Drop it"],
      kind: "result",
      data: { note },
    });
    const again = Option.isSome(answer) && answer.value.choice === "Run it again";
    const said = Option.isSome(answer) ? `${answer.value.choice}. ${answer.value.reason ?? ""}` : "no answer";
    yield* step("close", { returns: Schema.Void }, queue("finish", task.id, again ? "ready" : "done", `${said} ${note}`.slice(0, 1500)).pipe(Effect.asVoid));
    return { note };
  }),
);
