import { spawn } from "node:child_process";
import type { MessageDispatchHookContext } from "@get-bb/plugin-sdk";
import { z } from "zod";

export interface RoutedTarget {
  route?: string;
  capabilityClass?: string;
  providerId: string;
  model: string;
  reasoningLevel?: string;
}

export interface RouteOutput {
  stdout: string;
  candidates: RoutedTarget[];
}

export interface RouteCommandOptions {
  bbModelsPath: string;
  source?: string;
  parentThreadId?: string;
  title?: string;
  role?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}

export type DispatchGuardContext = Pick<
  MessageDispatchHookContext,
  "attempt" | "initiator" | "origin" | "senderThreadId"
> & {
  thread: Pick<MessageDispatchHookContext["thread"], "parentThreadId" | "status">;
  executionSources: Pick<
    MessageDispatchHookContext["executionSources"],
    "model" | "providerId"
  >;
};

export type DispatchGuardDecision =
  | { action: "proceed" }
  | { action: "reject"; message: string };

const ROUTE_TIMEOUT_MS = 15_000;

const routeEntrySchema = z.looseObject({
  route: z.string().nullish().catch(undefined),
  target: z.looseObject({
    providerId: z.string().trim().min(1),
    model: z.string().trim().min(1),
    reasoningLevel: z.string().trim().min(1).nullish().catch(undefined),
  }),
});

const routeOutputSchema = z.looseObject({
  class: z.string().nullish().catch(undefined),
  fallbacks: z.array(z.unknown()).nullish().catch(undefined),
});

function isBlank(value: string | undefined): boolean {
  return value === undefined || value.trim() === "";
}

export function shouldAutoRoute(input: {
  providerId?: string;
  model?: string;
}): boolean {
  return isBlank(input.providerId) && isBlank(input.model);
}

export function parseRouteCandidates(stdout: string): RoutedTarget[] {
  let json: unknown;
  try {
    json = JSON.parse(stdout);
  } catch {
    throw new Error(
      `route command printed invalid JSON: ${stdout.trim().slice(0, 200)}`,
    );
  }
  const output = routeOutputSchema.safeParse(json);
  if (!output.success) {
    throw new Error("route command printed no JSON object");
  }
  const capabilityClass = output.data.class ?? undefined;
  return [output.data, ...(output.data.fallbacks ?? [])].flatMap((entry) => {
    const parsed = routeEntrySchema.safeParse(entry);
    if (!parsed.success) return [];
    const { route, target } = parsed.data;
    return [
      {
        ...(route ? { route } : {}),
        ...(capabilityClass ? { capabilityClass } : {}),
        providerId: target.providerId,
        model: target.model,
        ...(target.reasoningLevel
          ? { reasoningLevel: target.reasoningLevel }
          : {}),
      },
    ];
  });
}

// `--name=value` keeps a title or role that starts with a dash an option value.
function routeArguments(opts: RouteCommandOptions): string[] {
  return [
    "route",
    "--harness",
    "bb",
    "--bb-models",
    opts.bbModelsPath,
    "--source",
    opts.source ?? "bb",
    ...(opts.parentThreadId ? ["--parent-thread-id", opts.parentThreadId] : []),
    ...(opts.title ? [`--title=${opts.title}`] : []),
    ...(opts.role ? [`--role=${opts.role}`] : []),
    "-",
  ];
}

export function runRouteCommand(
  command: string,
  task: string,
  opts: RouteCommandOptions,
): Promise<RouteOutput> {
  const executable = command.trim();
  const args = routeArguments(opts);
  const timeoutMs = opts.timeoutMs ?? ROUTE_TIMEOUT_MS;
  const timeout = AbortSignal.timeout(timeoutMs);
  const signal = opts.signal
    ? AbortSignal.any([opts.signal, timeout])
    : timeout;
  // A command with arguments goes through sh; the route arguments stay
  // positional parameters, so the shell never parses a title or role.
  const [file, argv] = /\s/u.test(executable)
    ? ["sh", ["-c", `exec ${executable} "$@"`, "sh", ...args]]
    : [executable, args];
  return new Promise((resolve, reject) => {
    const child = spawn(file, argv, {
      stdio: ["pipe", "pipe", "pipe"],
      signal,
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => {
      stdout += chunk;
    });
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => {
      stderr += chunk;
    });
    child.on("error", (error) => {
      reject(
        timeout.aborted && !opts.signal?.aborted
          ? new Error(`route command timed out after ${String(timeoutMs)}ms`)
          : error,
      );
    });
    child.on("close", (code) => {
      if (code !== 0) {
        reject(
          new Error(
            `route command exited with ${String(code)}: ${stderr.trim().slice(0, 500)}`,
          ),
        );
        return;
      }
      try {
        resolve({ stdout, candidates: parseRouteCandidates(stdout) });
      } catch (error) {
        reject(error);
      }
    });
    // A command that exits without reading its input closes the pipe early;
    // the exit code reports the failure.
    child.stdin.on("error", () => {});
    child.stdin.end(task);
  });
}

const UNROUTED_CHILD_MESSAGE =
  'This child thread names no provider or model. Use the delegate_task tool (or `"$BB_CLI" delegate spawn`) without providerId/model so `pick-model route` selects them automatically, or pass explicit --provider and --model when the user requested a specific model.';

// Only a thread's creation has both an origin and the `pending` status. A
// message from a parent to an idle or queued child also starts a turn without
// execution sources, but it has no origin, and it proceeds.
export function shouldRejectUnroutedChildDispatch(
  ctx: DispatchGuardContext,
  enabled: boolean,
): DispatchGuardDecision {
  const unrouted =
    enabled &&
    ctx.attempt === "start-turn" &&
    ctx.thread.status === "pending" &&
    ctx.thread.parentThreadId !== null &&
    ctx.initiator === "agent" &&
    ctx.senderThreadId !== null &&
    ctx.senderThreadId !== "mixed" &&
    ctx.origin !== null &&
    ctx.origin !== "plugin" &&
    ctx.executionSources.providerId !== "explicit" &&
    ctx.executionSources.model !== "explicit";
  return unrouted
    ? { action: "reject", message: UNROUTED_CHILD_MESSAGE }
    : { action: "proceed" };
}

const PARENT_INSTRUCTIONS = `# Automatic delegation routing

- Proactively delegate substantial work (multi-file edits, architecture, debugging, deep investigation, code review, or parallel subtasks) with the \`delegate_task\` tool, or \`"$BB_CLI" delegate spawn\` when the tool is unavailable. Omit \`providerId\` and \`model\`: bb then selects them with \`pick-model route\` (decision model).
- Do not pick a provider or model yourself unless the user explicitly names one.
- Do tiny local edits and lightweight checks directly in this session. Native subagents remain available for small same-session lookups.
- Do not run \`"$BB_CLI" thread spawn --parent-self\` without explicit \`--provider\` and \`--model\`.
- Archive a child thread with \`"$BB_CLI" thread archive <id>\` once its output is integrated.`;

const CHILD_INSTRUCTIONS = `# Delegated thread

You are running as a delegated child thread. Execute the task directly and do not re-delegate unless your task explicitly instructs otherwise.`;

export function buildDelegationInstructions(isChildThread: boolean): string {
  return isChildThread ? CHILD_INSTRUCTIONS : PARENT_INSTRUCTIONS;
}
