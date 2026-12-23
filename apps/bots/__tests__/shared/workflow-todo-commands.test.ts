/**
 * `/workflow` and `/todo` through the real GaiaClient and formatters, with only
 * the axios transport faked. Server payloads are typed by the generated API
 * models, so a reply that reads a field the API never sends fails here.
 */
import type {
  TaskCreateRequest,
  TaskListResponse,
} from "@gaia/shared/api/generated";
import {
  type CardTarget,
  type CommandContext,
  GaiaClient,
  todoCommand,
  workflowCommand,
} from "@gaia/shared/bots";
import { describe, expect, it, vi } from "vitest";
import { serverTask, serverWorkflow } from "./helpers/api-fixtures";

const ctx: CommandContext = { platform: "discord", platformUserId: "u-1" };

interface Transport {
  get: ReturnType<typeof vi.fn>;
  post: ReturnType<typeof vi.fn>;
  patch: ReturnType<typeof vi.fn>;
  delete: ReturnType<typeof vi.fn>;
}

function gaiaWith(responses: {
  get?: unknown;
  post?: unknown;
  patch?: unknown;
}): { gaia: GaiaClient; transport: Transport } {
  const transport: Transport = {
    get: vi.fn(async () => ({ data: responses.get })),
    post: vi.fn(async () => ({ data: responses.post })),
    patch: vi.fn(async () => ({ data: responses.patch })),
    delete: vi.fn(async () => ({ data: undefined })),
  };
  const gaia = new GaiaClient("http://gaia.test", "bot-key", "http://web.test");
  (gaia as unknown as { client: Transport }).client = transport;
  return { gaia, transport };
}

function replyTarget(): CardTarget & { sent: string[] } {
  const sent: string[] = [];
  const record = async (text: string) => {
    sent.push(text);
    return { id: "m", edit: async () => undefined };
  };
  return {
    sent,
    platform: "discord",
    send: vi.fn(record),
    sendEphemeral: vi.fn(record),
    sendCard: vi.fn(async () => ({ id: "m", edit: async () => undefined })),
    startTyping: vi.fn(async () => () => undefined),
  } as unknown as CardTarget & { sent: string[] };
}

async function run(
  command: typeof workflowCommand,
  gaia: GaiaClient,
  args: Record<string, string | boolean | undefined>,
  rawText?: string,
): Promise<string> {
  const target = replyTarget();
  await command.execute({ gaia, target, ctx, args, rawText });
  return target.sent.join("\n");
}

/** Everything on the user's Tasks page, so each command has to pick out its own. */
const EVERYTHING: TaskListResponse = {
  has_more: false,
  tasks: [
    serverTask({ id: "t-plain", title: "Buy milk" }),
    serverTask({ id: "t-urgent", title: "File taxes", priority: "high" }),
    serverTask({ id: "t-done", title: "Call mum", state: "done" }),
    serverWorkflow({ id: "wf-on", title: "Morning brief" }),
    serverWorkflow({ id: "wf-off", title: "Weekly digest", state: "paused" }),
    serverWorkflow({
      id: "wf-ask",
      title: "Clean my inbox",
      state: "on_demand",
      is_repeating: false,
    }),
    serverTask({
      id: "g-once",
      title: "Book the flights",
      assignee: "gaia",
      state: "running",
    }),
  ],
};

describe("/workflow", () => {
  it("lists what GAIA repeats or runs on demand, and whether each is on", async () => {
    const { gaia } = gaiaWith({ get: EVERYTHING });

    const reply = await run(workflowCommand, gaia, { subcommand: "list" });

    expect(reply).toContain("✅ **Morning brief**");
    expect(reply).toContain("⏸️ **Weekly digest**");
    expect(reply).toContain("**Clean my inbox**");
    expect(reply).not.toContain("Buy milk");
    expect(reply).not.toContain("Book the flights");
    expect(reply).not.toContain("undefined");
  });

  it("creates one that waits to be run, from a title and instructions", async () => {
    const { gaia, transport } = gaiaWith({
      post: serverWorkflow({ title: "Standup" }),
    });

    const reply = await run(workflowCommand, gaia, {
      subcommand: "create",
      title: "Standup",
      instructions: "Summarise what I did yesterday",
    });

    const expected: TaskCreateRequest = {
      title: "Standup",
      body: "Summarise what I did yesterday",
      assignee: "gaia",
    };
    expect(transport.post).toHaveBeenCalledWith(
      "/api/v1/tasks",
      expected,
      expect.anything(),
    );
    expect(reply).toMatch(/^✅ Workflow created!/);
    expect(reply).toContain("**Standup**");
  });

  it("creates from text input: first word is the title, the rest the instructions", async () => {
    const { gaia, transport } = gaiaWith({
      post: serverWorkflow({ title: "Standup" }),
    });

    await run(
      workflowCommand,
      gaia,
      { subcommand: "create" },
      "create Standup Summarise what I did yesterday",
    );

    expect(transport.post.mock.calls[0]?.[1]).toMatchObject({
      title: "Standup",
      body: "Summarise what I did yesterday",
    });
  });

  it("asks for instructions instead of sending a request with none", async () => {
    const { gaia, transport } = gaiaWith({});

    const reply = await run(
      workflowCommand,
      gaia,
      { subcommand: "create" },
      "create Standup",
    );

    expect(transport.post).not.toHaveBeenCalled();
    expect(reply).toContain("/workflow create <title> <instructions>");
  });

  it("starts a run of the one named and says which", async () => {
    const { gaia, transport } = gaiaWith({
      post: serverWorkflow({ id: "wf/1", state: "running" }),
    });

    const reply = await run(workflowCommand, gaia, {
      subcommand: "execute",
      id: "wf/1",
    });

    expect(transport.post.mock.calls[0]?.[0]).toBe("/api/v1/tasks/wf%2F1/runs");
    expect(reply).toBe("✅ Started: Morning brief");
  });
});

describe("/todo", () => {
  it("lists the user's own open tasks, without a priority tag for priority none", async () => {
    const { gaia } = gaiaWith({ get: EVERYTHING });

    const reply = await run(todoCommand, gaia, {
      subcommand: "list",
      completed: false,
    });

    expect(reply).toContain("**Buy milk**");
    expect(reply).toContain("**File taxes** [HIGH]");
    expect(reply).not.toContain("[NONE]");
    expect(reply).not.toContain("Call mum");
    expect(reply).not.toContain("Morning brief");
  });

  it("asks for finished ones when told to, and lists only those", async () => {
    const { gaia, transport } = gaiaWith({ get: EVERYTHING });

    const reply = await run(todoCommand, gaia, {
      subcommand: "list",
      completed: true,
    });

    expect(transport.get.mock.calls[0]?.[0]).toBe(
      "/api/v1/tasks?include_done=true",
    );
    expect(reply).toContain("☑️ **Call mum**");
    expect(reply).not.toContain("Buy milk");
  });

  it("confirms a created todo without rename debris", async () => {
    const { gaia } = gaiaWith({ post: serverTask({ title: "Call mum" }) });

    const reply = await run(todoCommand, gaia, {
      subcommand: "add",
      title: "Call mum",
    });

    expect(reply).toMatch(/^✅ Todo created!/);
    expect(reply).toContain("**Call mum**");
    expect(reply).not.toContain("[NONE]");
  });

  it("ticks one off", async () => {
    const { gaia, transport } = gaiaWith({
      patch: serverTask({ title: "Buy milk", state: "done" }),
    });

    const reply = await run(todoCommand, gaia, {
      subcommand: "complete",
      id: "t-1",
    });

    expect(transport.patch).toHaveBeenCalledWith(
      "/api/v1/tasks/t-1",
      { is_done: true },
      expect.anything(),
    );
    expect(reply).toContain("Buy milk");
  });
});
