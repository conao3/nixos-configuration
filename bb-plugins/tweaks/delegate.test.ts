import assert from "node:assert/strict";
import { chmod, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import {
  buildDelegationInstructions,
  type DispatchGuardContext,
  parseRouteCandidates,
  runRouteCommand,
  shouldAutoRoute,
  shouldRejectUnroutedChildDispatch,
} from "./delegate.ts";

const routeJson = {
  class: "sonnet",
  route: "sonnet-nexus",
  target: { providerId: "acp-opencode", model: "nexus/auto", reasoningLevel: "high" },
  fallbacks: [
    { route: "sonnet-codex", target: { providerId: "codex", model: "gpt" } },
  ],
  decision: { selectedClass: "sonnet", classConfidence: 0.85, fallback: false },
};

const routedCandidates = [
  {
    route: "sonnet-nexus",
    capabilityClass: "sonnet",
    providerId: "acp-opencode",
    model: "nexus/auto",
    reasoningLevel: "high",
  },
  {
    route: "sonnet-codex",
    capabilityClass: "sonnet",
    providerId: "codex",
    model: "gpt",
  },
];

async function script(t: TestContext, body: string) {
  const directory = await mkdtemp(join(tmpdir(), "tweaks-delegate-test-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const path = join(directory, "pick-model");
  await writeFile(path, `#!/bin/sh\n${body}\n`);
  await chmod(path, 0o755);
  return { directory, path };
}

test("shouldAutoRoute is true only without a provider and a model", () => {
  assert.equal(shouldAutoRoute({}), true);
  assert.equal(shouldAutoRoute({ providerId: "", model: "  " }), true);
  assert.equal(shouldAutoRoute({ providerId: "codex" }), false);
  assert.equal(shouldAutoRoute({ model: "gpt" }), false);
  assert.equal(shouldAutoRoute({ providerId: "codex", model: "gpt" }), false);
});

test("parseRouteCandidates orders the target before its fallbacks", () => {
  assert.deepEqual(
    parseRouteCandidates(JSON.stringify(routeJson)),
    routedCandidates,
  );
});

test("parseRouteCandidates skips entries without a provider or a model", () => {
  assert.deepEqual(parseRouteCandidates("{}"), []);
  assert.deepEqual(
    parseRouteCandidates(
      JSON.stringify({ class: "opus", route: null, target: null, fallbacks: [] }),
    ),
    [],
  );
  assert.deepEqual(
    parseRouteCandidates(
      JSON.stringify({
        target: { providerId: "codex" },
        fallbacks: [
          null,
          { target: { providerId: "", model: "gpt" } },
          { target: { providerId: "codex", model: "gpt", reasoningLevel: null } },
        ],
      }),
    ),
    [{ providerId: "codex", model: "gpt" }],
  );
});

test("parseRouteCandidates rejects output that is not a JSON object", () => {
  assert.throws(() => parseRouteCandidates("no route"), /invalid JSON: no route/u);
  assert.throws(() => parseRouteCandidates("null"), /no JSON object/u);
});

for (const withArguments of [false, true]) {
  test(`runRouteCommand pipes the task and passes arguments verbatim ${
    withArguments ? "through a command with arguments" : "to an executable"
  }`, async (t) => {
    const { directory, path } = await script(
      t,
      `directory=$(dirname "$0")
cat > "$directory/stdin"
printf '%s\\0' "$@" > "$directory/argv"
cat "$directory/output"`,
    );
    await writeFile(join(directory, "output"), JSON.stringify(routeJson));
    const title = `-t "$(touch ${directory}/injected)"; 'x'`;
    const result = await runRouteCommand(
      withArguments ? `${path} --prefix` : path,
      "Fix the bug\nand test it",
      {
        bbModelsPath: "/tmp/models.json",
        parentThreadId: "thr_parent",
        title,
        role: "reviewer; `id`",
      },
    );
    assert.deepEqual(result.candidates, routedCandidates);
    assert.equal(
      await readFile(join(directory, "stdin"), "utf8"),
      "Fix the bug\nand test it",
    );
    assert.deepEqual(
      (await readFile(join(directory, "argv"), "utf8")).split("\0").slice(0, -1),
      [
        ...(withArguments ? ["--prefix"] : []),
        "route",
        "--harness",
        "bb",
        "--bb-models",
        "/tmp/models.json",
        "--source",
        "bb",
        "--parent-thread-id",
        "thr_parent",
        `--title=${title}`,
        "--role=reviewer; `id`",
        "-",
      ],
    );
    await assert.rejects(readFile(join(directory, "injected")), /ENOENT/u);
  });
}

test("runRouteCommand rejects a failed, missing or slow command", async (t) => {
  const bbModelsPath = "/tmp/models.json";
  const failing = await script(t, "echo no usable route >&2; exit 1");
  await assert.rejects(
    runRouteCommand(failing.path, "x".repeat(1_000_000), { bbModelsPath }),
    /exited with 1: no usable route/u,
  );
  await assert.rejects(
    runRouteCommand(join(failing.directory, "missing"), "x", { bbModelsPath }),
    /ENOENT/u,
  );
  const slow = await script(t, "exec sleep 5");
  await assert.rejects(
    runRouteCommand(slow.path, "x", { bbModelsPath, timeoutMs: 50 }),
    /timed out after 50ms/u,
  );
  await assert.rejects(
    runRouteCommand(slow.path, "x", { bbModelsPath, signal: AbortSignal.abort() }),
    { name: "AbortError" },
  );
});

const unroutedChild: DispatchGuardContext = {
  attempt: "start-turn",
  initiator: "agent",
  origin: "cli",
  senderThreadId: "thr_parent",
  thread: { parentThreadId: "thr_parent", status: "pending" },
  executionSources: { providerId: null, model: null },
};

test("the dispatch guard rejects an agent's unrouted child spawn", () => {
  const decision = shouldRejectUnroutedChildDispatch(unroutedChild, true);
  assert.equal(decision.action, "reject");
  assert.match(
    decision.action === "reject" ? decision.message : "",
    /delegate_task.*delegate spawn.*--provider and --model/u,
  );
  assert.equal(
    shouldRejectUnroutedChildDispatch(
      {
        ...unroutedChild,
        executionSources: {
          providerId: "client-preference",
          model: "client-preference",
        },
      },
      true,
    ).action,
    "reject",
  );
});

const allowed: Record<string, Partial<DispatchGuardContext>> = {
  "an explicit provider": {
    executionSources: { providerId: "explicit", model: null },
  },
  "an explicit model": {
    executionSources: { providerId: null, model: "explicit" },
  },
  "a user's thread": { initiator: "user", senderThreadId: null },
  "a plugin's thread": { origin: "plugin" },
  "a top-level thread": { thread: { parentThreadId: null, status: "pending" } },
  "messages from several senders": { senderThreadId: "mixed" },
  "a message that joins a running turn": {
    attempt: "join-turn",
    origin: null,
    thread: { parentThreadId: "thr_parent", status: "active" },
  },
  "a parent's follow-up to an idle child": {
    origin: null,
    thread: { parentThreadId: "thr_parent", status: "idle" },
  },
  "a parent's message to a queued child": { origin: null },
};

for (const [name, overrides] of Object.entries(allowed)) {
  test(`the dispatch guard allows ${name}`, () => {
    assert.deepEqual(
      shouldRejectUnroutedChildDispatch({ ...unroutedChild, ...overrides }, true),
      { action: "proceed" },
    );
  });
}

test("the dispatch guard allows everything when disabled", () => {
  assert.deepEqual(shouldRejectUnroutedChildDispatch(unroutedChild, false), {
    action: "proceed",
  });
});

test("top-level threads get the routing policy and child threads do not", () => {
  const parent = buildDelegationInstructions(false);
  assert.match(parent, /delegate_task/u);
  assert.match(parent, /"\$BB_CLI" delegate spawn/u);
  assert.match(parent, /pick-model route/u);
  assert.match(parent, /thread archive <id>/u);
  const child = buildDelegationInstructions(true);
  assert.match(child, /do not re-delegate unless/u);
  assert.doesNotMatch(child, /Proactively delegate/u);
});
