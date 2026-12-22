import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  type BbPluginApi,
  cliCommand,
  defineCli,
  PluginCliError,
} from "@get-bb/plugin-sdk";
import { z } from "zod";
import { clientHostName } from "./client-host";
import {
  buildDelegationInstructions,
  type RoutedTarget,
  runRouteCommand,
  shouldAutoRoute,
  shouldRejectUnroutedChildDispatch,
} from "./delegate";
import { buildTitlePrompt, cleanTitle, runTitleCommand } from "./title";

const TITLE_INTERVAL_KEY_PREFIX = "title-interval:";

const automationListSchema = z.array(
  z.looseObject({
    id: z.string().optional(),
    projectId: z.string().optional(),
    enabled: z.boolean().optional(),
    trigger: z.looseObject({ triggerType: z.string() }).optional(),
    runCount: z.number().optional(),
    lastRunStatus: z.string().nullable().optional(),
  }),
);

const ISOLATIONS = ["reuse", "worktree"] as const;
const PARENT_NOTIFICATIONS = ["auto", "stuck", "off"] as const;
const VISIBILITIES = ["visible", "hidden"] as const;
const PERMISSION_MODES = ["accept-edits", "auto", "full"] as const;

const optionalText = z
  .string()
  .optional()
  .transform((value) => value?.trim() || undefined);

const delegateParametersSchema = z.object({
  task: z
    .string()
    .trim()
    .min(1)
    .describe("Self-contained task prompt for the child thread"),
  title: optionalText.describe("Title of the child thread"),
  role: optionalText.describe(
    "Role of the child, such as implementer or reviewer; a hint for routing",
  ),
  isolation: z
    .enum(ISOLATIONS)
    .optional()
    .describe(
      "reuse (default) runs in this thread's environment; worktree creates a new managed worktree",
    ),
  baseBranch: optionalText.describe(
    "Base branch of the new worktree; needs isolation worktree",
  ),
  projectId: optionalText.describe("Project ID; defaults to this project"),
  environmentId: optionalText.describe(
    "Existing environment to run in; takes precedence over isolation",
  ),
  providerId: optionalText.describe(
    "Set only when the user names a provider; omit for automatic routing",
  ),
  model: optionalText.describe(
    "Set only when the user names a model; omit for automatic routing",
  ),
  reasoningLevel: optionalText.describe(
    "Set only when the user names a reasoning level",
  ),
  parentNotifications: z
    .enum(PARENT_NOTIFICATIONS)
    .optional()
    .describe(
      "Which turn outcomes wake this thread: auto (default, every outcome), stuck, or off",
    ),
  visibility: z
    .enum(VISIBILITIES)
    .optional()
    .describe("Defaults to the visibility of this thread"),
  permissionMode: z
    .enum(PERMISSION_MODES)
    .optional()
    .describe("Defaults to the permission mode of this thread"),
});

type DelegateParameters = z.output<typeof delegateParametersSchema>;

interface DelegateCaller {
  threadId?: string;
  projectId?: string;
  signal?: AbortSignal;
}

type SpawnArgs = Parameters<BbPluginApi["sdk"]["threads"]["spawn"]>[0];
type ModelsCatalog = Record<
  string,
  Awaited<ReturnType<BbPluginApi["sdk"]["providers"]["models"]>>["models"]
>;

const CATALOG_TTL_MS = 60_000;
const CATALOG_PROVIDER_TIMEOUT_MS = 10_000;
const catalogCache = new Map<
  string,
  { expiresAt: number; catalog: Promise<ModelsCatalog> }
>();

async function loadBbModelsCatalog(
  bb: BbPluginApi,
  hostId?: string,
): Promise<ModelsCatalog> {
  const host = hostId ? { hostId } : {};
  const providers = (await bb.sdk.providers.list(host)).filter(
    ({ available }) => available,
  );
  const results = await Promise.allSettled(
    providers.map(({ id }) =>
      bb.sdk.providers.models({
        providerId: id,
        preferCached: true,
        signal: AbortSignal.timeout(CATALOG_PROVIDER_TIMEOUT_MS),
        ...host,
      }),
    ),
  );
  return Object.fromEntries(
    results.flatMap((result, index) => {
      const provider = providers[index];
      return provider !== undefined &&
        result.status === "fulfilled" &&
        result.value.modelLoadError === null
        ? [[provider.id, result.value.models]]
        : [];
    }),
  );
}

function collectBbModelsCatalog(
  bb: BbPluginApi,
  hostId?: string,
): Promise<ModelsCatalog> {
  const key = hostId ?? "";
  const cached = catalogCache.get(key);
  if (cached !== undefined && cached.expiresAt > Date.now()) {
    return cached.catalog;
  }
  const catalog = loadBbModelsCatalog(bb, hostId);
  const entry = { expiresAt: Date.now() + CATALOG_TTL_MS, catalog };
  catalogCache.set(key, entry);
  const forget = () => {
    if (catalogCache.get(key) === entry) catalogCache.delete(key);
  };
  catalog.then((value) => {
    if (Object.keys(value).length === 0) forget();
  }, forget);
  return catalog;
}

async function routeTask(
  command: string,
  catalog: ModelsCatalog,
  params: DelegateParameters,
  caller: DelegateCaller,
): Promise<RoutedTarget[]> {
  const directory = await mkdtemp(join(tmpdir(), "bb-tweaks-route-"));
  try {
    const bbModelsPath = join(directory, "models.json");
    await writeFile(bbModelsPath, JSON.stringify(catalog));
    const { candidates } = await runRouteCommand(command, params.task, {
      bbModelsPath,
      source: "bb",
      parentThreadId: caller.threadId,
      title: params.title,
      role: params.role,
      signal: caller.signal,
    });
    if (candidates.length === 0) {
      throw new Error("route command printed no usable target");
    }
    return candidates;
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

// bb ignores an execution field that `executionInputSources` does not mark.
function executionFields(
  fields: Pick<
    SpawnArgs,
    "model" | "permissionMode" | "providerId" | "reasoningLevel"
  >,
) {
  const given = Object.entries(fields).filter(
    ([, value]) => value !== undefined,
  );
  return given.length === 0
    ? {}
    : {
        ...fields,
        executionInputSources: Object.fromEntries(
          given.map(([name]) => [name, "explicit" as const]),
        ),
      };
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function spawnDelegatedThread(
  bb: BbPluginApi,
  settings: { pickModelCommand: string },
  params: DelegateParameters,
  caller: DelegateCaller,
) {
  if (params.baseBranch && params.isolation !== "worktree") {
    throw new Error("baseBranch needs isolation worktree");
  }
  const parent = caller.threadId
    ? await bb.sdk.threads.get({ threadId: caller.threadId })
    : null;
  const projectId = params.projectId ?? caller.projectId ?? parent?.projectId;
  if (projectId === undefined) {
    throw new Error("No project: pass a project ID or a parent thread");
  }
  const parentEnvironmentId = parent?.environmentId ?? undefined;
  const reusedEnvironmentId =
    params.environmentId ??
    (params.isolation !== "worktree" && parent?.projectId === projectId
      ? parentEnvironmentId
      : undefined);
  const hostEnvironmentId = reusedEnvironmentId ?? parentEnvironmentId;
  const hostId = hostEnvironmentId
    ? (await bb.sdk.environments.get({ environmentId: hostEnvironmentId }))
        .hostId
    : undefined;
  const environment: SpawnArgs["environment"] = reusedEnvironmentId
    ? { type: "reuse", environmentId: reusedEnvironmentId }
    : params.isolation === "worktree"
      ? {
          type: "host",
          ...(hostId ? { hostId } : {}),
          workspace: {
            type: "managed-worktree",
            baseBranch: params.baseBranch
              ? { kind: "named", name: params.baseBranch }
              : { kind: "default" },
          },
        }
      : { type: "project-default" };

  async function spawnThread(
    execution: Pick<SpawnArgs, "model" | "providerId" | "reasoningLevel">,
    routed: { target?: RoutedTarget; fallback: boolean },
  ) {
    caller.signal?.throwIfAborted();
    const thread = await bb.sdk.threads.spawn({
      projectId: projectId as string,
      environment,
      prompt: params.task,
      parentNotifications: params.parentNotifications ?? "auto",
      ...(caller.threadId
        ? { parentThreadId: caller.threadId, senderThreadId: caller.threadId }
        : {}),
      ...(params.title ? { title: params.title } : {}),
      ...(params.visibility ? { visibility: params.visibility } : {}),
      ...executionFields({
        ...execution,
        permissionMode: params.permissionMode,
      }),
    });
    const result = {
      threadId: thread.id,
      title: thread.title,
      status: thread.status,
      providerId: thread.providerId,
      model: execution.model ?? null,
      reasoningLevel: execution.reasoningLevel ?? null,
      route: routed.target?.route ?? null,
      class: routed.target?.capabilityClass ?? null,
      fallback: routed.fallback,
    };
    bb.log.info(`delegated task ${JSON.stringify({
      parentThreadId: caller.threadId ?? null,
      ...result,
      title: undefined,
    })}`);
    return result;
  }

  if (!shouldAutoRoute(params)) {
    return spawnThread(
      {
        providerId: params.providerId,
        model: params.model,
        reasoningLevel: params.reasoningLevel,
      },
      { fallback: false },
    );
  }

  const command = settings.pickModelCommand.trim();
  let catalog: ModelsCatalog = {};
  let candidates: RoutedTarget[] = [];
  if (command !== "") {
    try {
      catalog = await collectBbModelsCatalog(bb, hostId);
      candidates = await routeTask(command, catalog, params, caller);
    } catch (error) {
      caller.signal?.throwIfAborted();
      bb.log.warn(`could not route a delegated task: ${errorMessage(error)}`);
    }
  }
  for (const target of candidates) {
    const requestedLevel = catalog[target.providerId]
      ?.find(({ id }) => id === target.model)
      ?.supportedReasoningEfforts.find(
        ({ reasoningEffort }) => reasoningEffort === params.reasoningLevel,
      )?.reasoningEffort;
    try {
      return await spawnThread(
        {
          providerId: target.providerId,
          model: target.model,
          reasoningLevel: requestedLevel ?? target.reasoningLevel,
        },
        { target, fallback: false },
      );
    } catch (error) {
      caller.signal?.throwIfAborted();
      bb.log.warn(
        `could not spawn on ${target.providerId} ${target.model}: ${errorMessage(error)}`,
      );
    }
  }
  return spawnThread({}, { fallback: true });
}

export default async function plugin(bb: BbPluginApi) {
  const settings = bb.settings.define({
    titleRegenerateEvery: {
      type: "number",
      label: "Regenerate a thread's title every N user messages (0 turns it off)",
      default: 10,
    },
    titleInstructions: {
      type: "string",
      label:
        "Instructions for thread titles (used with the title command; empty keeps bb's own titles)",
      default: "",
    },
    titleCommand: {
      type: "string",
      label:
        "Shell command that reads a title prompt on stdin and prints the title",
      default: "",
    },
    deleteFinishedOnceAutomations: {
      type: "boolean",
      label: "Delete one-shot automations after a successful run",
      default: true,
    },
    tailscaleCommand: {
      type: "string",
      label:
        "tailscale command that resolves which tailnet host a browser opens bb from",
      default: "tailscale",
    },
    pickModelCommand: {
      type: "string",
      label:
        "Command that runs pick-model for automatic subagent routing (empty disables auto-routing)",
      default: "pick-model",
    },
    autoRouteDelegation: {
      type: "boolean",
      label:
        "Auto-route subagent delegation and guard unrouted child thread spawns",
      default: true,
    },
  });

  let { autoRouteDelegation } = await settings.get();
  settings.onChange((next) => {
    autoRouteDelegation = next.autoRouteDelegation;
  });

  bb.agents.registerTool({
    name: "delegate_task",
    description:
      "Delegate a task to a new child thread. Omit providerId and model: bb then selects them automatically with `pick-model route`. Set them only when the user names a specific provider or model. Returns the child thread ID and the selected provider and model.",
    presentation: {
      label: { pending: "Delegating task", completed: "Delegated task" },
    },
    parameters: delegateParametersSchema,
    async execute(params, ctx) {
      const result = await spawnDelegatedThread(
        bb,
        await settings.get(),
        params,
        ctx,
      );
      return JSON.stringify(result, null, 2);
    },
  });

  bb.cli.register(
    defineCli({
      name: "delegate",
      summary: "Spawn an auto-routed child thread using pick-model route",
      commands: {
        spawn: cliCommand({
          summary: "Spawn a child thread for a task",
          description:
            "Omit --provider and --model to select them with pick-model route. The thread that runs the command becomes the parent.",
          options: {
            prompt: {
              type: "string",
              required: true,
              stdin: true,
              placeholder: "text",
              description:
                "Task prompt; --prompt-stdin reads multi-line text from stdin",
            },
            title: {
              type: "string",
              placeholder: "text",
              description: "Title of the child thread",
            },
            role: {
              type: "string",
              placeholder: "text",
              description: "Role of the child; a hint for routing",
            },
            project: {
              type: "string",
              placeholder: "id",
              description: "Project ID; defaults to the parent's project",
            },
            "parent-thread": {
              type: "string",
              placeholder: "id",
              description: "Parent thread ID; defaults to the current thread",
            },
            isolation: {
              type: "enum",
              values: ISOLATIONS,
              default: "reuse",
              description:
                "Run in the parent's environment or in a new managed worktree",
            },
            "base-branch": {
              type: "string",
              placeholder: "branch",
              description:
                "Base branch of the new worktree; needs --isolation worktree",
            },
            environment: {
              type: "string",
              placeholder: "id",
              description:
                "Existing environment ID; takes precedence over --isolation",
            },
            provider: {
              type: "string",
              placeholder: "id",
              description:
                "Provider ID the user requested; omit for automatic routing",
            },
            model: {
              type: "string",
              placeholder: "id",
              description:
                "Model ID the user requested; omit for automatic routing",
            },
            "reasoning-level": {
              type: "string",
              placeholder: "level",
              description: "Reasoning level the user requested",
            },
            "parent-notifications": {
              type: "enum",
              values: PARENT_NOTIFICATIONS,
              default: "auto",
              description: "Which turn outcomes wake the parent thread",
            },
            visibility: {
              type: "enum",
              values: VISIBILITIES,
              description: "Defaults to the parent's visibility",
            },
            "permission-mode": {
              type: "enum",
              values: PERMISSION_MODES,
              description: "Defaults to the parent's permission mode",
            },
            json: {
              type: "boolean",
              description: "Print machine-readable JSON output",
            },
          },
          async run({ options }, ctx) {
            const params = delegateParametersSchema.safeParse({
              task: options.prompt,
              title: options.title,
              role: options.role,
              isolation: options.isolation,
              baseBranch: options["base-branch"],
              projectId: options.project,
              environmentId: options.environment,
              providerId: options.provider,
              model: options.model,
              reasoningLevel: options["reasoning-level"],
              parentNotifications: options["parent-notifications"],
              visibility: options.visibility,
              permissionMode: options["permission-mode"],
            });
            if (!params.success) {
              throw new PluginCliError("--prompt must not be empty", {
                code: "invalid_value",
              });
            }
            const parentThread = options["parent-thread"]?.trim();
            try {
              const result = await spawnDelegatedThread(
                bb,
                await settings.get(),
                params.data,
                parentThread
                  ? { threadId: parentThread, signal: ctx.signal }
                  : ctx,
              );
              return {
                exitCode: 0,
                stdout: options.json
                  ? `${JSON.stringify(result, null, 2)}\n`
                  : `Thread spawned: ${result.threadId}\nProvider: ${result.providerId}\nModel: ${result.model ?? "(default)"}\nRoute: ${result.route ?? "(none)"}\n`,
              };
            } catch (error) {
              throw new PluginCliError(errorMessage(error), {
                code: "delegate_failed",
              });
            }
          },
        }),
      },
    }),
  );

  bb.agents.configure((context) => {
    if (context.origin?.pluginId === "side-chat" || !autoRouteDelegation) {
      return { tools: [], skills: [] };
    }
    return {
      tools: ["delegate_task"],
      skills: [],
      instructions: buildDelegationInstructions(
        context.thread.parentThreadId !== null,
      ),
    };
  });

  // bb fails every dispatch while this hook throws, so an error proceeds.
  bb.experimental_hooks.on("message.dispatch", (ctx) => {
    try {
      return shouldRejectUnroutedChildDispatch(ctx, autoRouteDelegation);
    } catch (error) {
      bb.log.warn(`dispatch guard failed: ${errorMessage(error)}`);
      return { action: "proceed" };
    }
  });

  bb.http.route("GET", "/client-host", async (c) => {
    const { tailscaleCommand } = await settings.get();
    const hostName = await clientHostName(
      c.req.header("x-forwarded-for"),
      tailscaleCommand,
    );
    return c.json({ hostName });
  });

  async function writeTitle(
    threadId: string,
    currentTitle: string | null,
    instructions: string,
    command: string,
  ): Promise<void> {
    const outline = await bb.sdk.threads.conversationOutline({ threadId });
    const output = await runTitleCommand(
      command,
      buildTitlePrompt(instructions, currentTitle, outline.items),
    );
    const title = cleanTitle(output);
    if (title === null) throw new Error("title command printed no title");
    await bb.sdk.threads.update({ threadId, title });
  }

  async function regenerateTitleOnInterval(
    threadId: string,
    currentTitle: string | null,
  ): Promise<void> {
    const { titleRegenerateEvery, titleInstructions, titleCommand } =
      await settings.get();
    if (!Number.isInteger(titleRegenerateEvery) || titleRegenerateEvery < 1) {
      return;
    }
    const custom =
      titleInstructions.trim() !== "" && titleCommand.trim() !== "";
    const outline = await bb.sdk.threads.conversationOutline({
      threadId,
      role: "user",
    });
    const interval = Math.floor(outline.items.length / titleRegenerateEvery);
    const key = `${TITLE_INTERVAL_KEY_PREFIX}${threadId}`;
    const previous = await bb.storage.kv.get<number>(key);
    if (interval === previous) return;
    await bb.storage.kv.set(key, interval);
    if (
      previous === undefined
        ? !custom && outline.items.length % titleRegenerateEvery !== 0
        : interval < previous
    ) {
      return;
    }
    if (custom) {
      await writeTitle(threadId, currentTitle, titleInstructions, titleCommand);
    } else {
      await bb.sdk.threads.experimental_regenerateTitle({ threadId });
    }
    bb.log.info(`regenerated title ${JSON.stringify({
      threadId,
      userMessages: outline.items.length,
      custom,
    })}`);
  }

  async function deleteFinishedOnceAutomations(
    projectId: string,
  ): Promise<void> {
    const { deleteFinishedOnceAutomations: enabled } = await settings.get();
    if (!enabled) return;
    const automations = await bb.sdk.plugins.callRpc({
      pluginId: "automations",
      method: "automations_list",
      input: { projectId },
      outputSchema: automationListSchema,
    });
    for (const automation of automations) {
      if (
        automation.id === undefined ||
        automation.trigger?.triggerType !== "once" ||
        automation.enabled !== false ||
        (automation.runCount ?? 0) < 1 ||
        automation.lastRunStatus !== "succeeded"
      ) {
        continue;
      }
      await bb.sdk.plugins.callRpc({
        pluginId: "automations",
        method: "automations_delete",
        input: { projectId, automationId: automation.id },
        outputSchema: z.unknown(),
      });
      bb.log.info(`deleted finished one-shot automation ${JSON.stringify({
        projectId,
        automationId: automation.id,
      })}`);
    }
  }

  bb.events.on("thread.idle", async ({ thread }) => {
    await regenerateTitleOnInterval(thread.id, thread.title);
    await deleteFinishedOnceAutomations(thread.projectId);
  });

  bb.events.on("thread.deleted", async ({ thread }) => {
    await bb.storage.kv.delete(`${TITLE_INTERVAL_KEY_PREFIX}${thread.id}`);
  });
}
