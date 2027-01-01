// swarm: a strong model splits a big job, builders work side by side in their own worktrees,
// each part gets 3 tries, one agent joins the parts, and the review gate checks the result.
// A small job goes to one builder. The result stays on a branch. Nothing is merged.
// Start: t3 workflow start swarm --key <name> --input '{"goal":"...","places":[{"project":"/path"}]}'
const { workflow, agent, ask, stop, title, within } = T3;

const Place = Schema.Struct({
  project: Schema.String, // the folder or project id on that computer
  environment: Schema.optional(Schema.String), // a linked computer; leave out for this one
  name: Schema.optional(Schema.String),
});
const Built = Schema.Struct({
  passed: Schema.Boolean,
  branch: Schema.String,
  commit: Schema.String,
  testCommand: Schema.String,
  testResult: Schema.String,
  summary: Schema.String,
});
const claude = (model: string, effort: string) => ({
  instanceId: "claudeAgent",
  model,
  options: [{ id: "effort", value: effort }],
});

const RULES = `Rules: work only in this worktree. Commit to its branch. Never push to main, merge, comment, post, deploy, spend money or use sudo.
Keep it clean: no copies of the repo, put temporary files in the worktree, and stop every server, daemon, simulator and emulator you started.
For a real phone, use the phone-lab skill first.`;

workflow(
  "swarm",
  {
    version: 1,
    payload: Schema.Struct({
      goal: Schema.String,
      places: Schema.Array(Place),
      base: Schema.optional(Schema.String), // default origin/main
      planner: Schema.optional(Schema.String), // default Opus; claude-fable-5-2 also works
      builder: Schema.optional(Schema.String),
    }),
    asks: { stuck: "A part is stuck" },
  },
  Effect.fn(function* (job, run) {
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
              agent.try(`build-${i + 1}-r${round}-t${attempt}`, { ...options, brief, returns: Built, timeout: "2 hours" }),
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
      returns: Built,
    });
    return done.value;
  }),
);
