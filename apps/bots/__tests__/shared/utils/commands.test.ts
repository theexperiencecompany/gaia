/**
 * Tests for shared bot command handlers.
 *
 * These handlers are the core business logic used by all three bot platforms
 * (Discord, Slack, Telegram). A bug here affects every bot simultaneously.
 *
 * Tests verify:
 * - Correct GaiaClient method called with correct args
 * - Response formatted correctly on success
 * - formatBotError returned on API failure (never throws)
 * - Missing required args return usage hints instead of empty calls
 * - Subcommand dispatch routes to the right handler
 */

import type { CommandContext, GaiaClient } from "@gaia/shared/bots";
import {
  type Card,
  type CardTarget,
  dispatchTodoSubcommand,
  dispatchWorkflowSubcommand,
  GaiaApiError,
  handleConversationList,
  handleNewConversation,
  handleTodoComplete,
  handleTodoCreate,
  handleTodoDelete,
  handleTodoList,
  handleWorkflowCreate,
  handleWorkflowDelete,
  handleWorkflowExecute,
  handleWorkflowGet,
  handleWorkflowList,
  helpCommand,
  linkActions,
  stopCommand,
  temporaryCommand,
  withWideEvent,
} from "@gaia/shared/bots";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serverTodo, serverWorkflow } from "../helpers/api-fixtures";
import { captureBotEvents } from "../helpers/capture-bot-event";

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const ctx: CommandContext = {
  platform: "telegram",
  platformUserId: "user-42",
  channelId: "chan-1",
  profile: null,
};

function makeGaia() {
  return {
    listWorkflows: vi.fn(),
    executeWorkflow: vi.fn(),
    getWorkflow: vi.fn(),
    createWorkflow: vi.fn(),
    deleteWorkflow: vi.fn(),
    listTodos: vi.fn(),
    createTodo: vi.fn(),
    completeTodo: vi.fn(),
    deleteTodo: vi.fn(),
    listConversations: vi.fn(),
    resetSession: vi.fn(),
    stopConversation: vi.fn(),
    getFrontendUrl: vi.fn().mockReturnValue("https://heygaia.io"),
  } as unknown as GaiaClient;
}

// ---------------------------------------------------------------------------
// Workflow handlers
// ---------------------------------------------------------------------------

describe("handleWorkflowList", () => {
  it("returns formatted workflow list on success", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listWorkflows).mockResolvedValue({
      workflows: [serverWorkflow({ id: "wf-1", title: "Daily Standup" })],
    });

    const result = await handleWorkflowList(gaia, ctx);

    expect(gaia.listWorkflows).toHaveBeenCalledWith(ctx);
    expect(result).toContain("Daily Standup");
    expect(result).toContain("wf-1");
  });

  it("returns empty list message when no workflows", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listWorkflows).mockResolvedValue({
      workflows: [],
    } as never);

    const result = await handleWorkflowList(gaia, ctx);

    expect(result).toContain("No workflows found");
  });

  it("returns error message on API failure", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listWorkflows).mockRejectedValue(new Error("Network error"));

    const result = await handleWorkflowList(gaia, ctx);

    expect(result).toBe(
      "GAIA is having trouble right now. Try again in a minute.",
    );
  });
});

describe("handleWorkflowExecute", () => {
  it("returns execution started message with the execution ID", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.executeWorkflow).mockResolvedValue({
      execution_id: "exec-123",
      message: "Workflow execution started",
    });

    const result = await handleWorkflowExecute(gaia, "wf-1", ctx);

    expect(gaia.executeWorkflow).toHaveBeenCalledWith("wf-1", ctx);
    expect(result).toBe(
      "✅ Workflow execution started!\nExecution ID: exec-123",
    );
  });

  it("returns error on failure", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.executeWorkflow).mockRejectedValue({
      response: { status: 404 },
    });

    const result = await handleWorkflowExecute(gaia, "missing", ctx);

    expect(result).toBe(
      "GAIA is having trouble right now. Try again in a minute.",
    );
  });
});

describe("handleWorkflowGet", () => {
  it("returns formatted workflow on success", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.getWorkflow).mockResolvedValue(
      serverWorkflow({ id: "wf-1", title: "My Workflow" }),
    );

    const result = await handleWorkflowGet(gaia, "wf-1", ctx);

    expect(gaia.getWorkflow).toHaveBeenCalledWith("wf-1", ctx);
    expect(result).toContain("My Workflow");
  });

  it("returns not found on 404", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.getWorkflow).mockRejectedValue({
      response: { status: 404 },
    });

    const result = await handleWorkflowGet(gaia, "bad-id", ctx);

    expect(result).toBe(
      "GAIA is having trouble right now. Try again in a minute.",
    );
  });
});

describe("handleWorkflowCreate", () => {
  it("creates a manual workflow whose prompt is the instructions, delivered to the chat", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.createWorkflow).mockResolvedValue(
      serverWorkflow({ id: "new-wf", title: "New Flow" }),
    );

    const result = await handleWorkflowCreate(gaia, "New Flow", "Desc", ctx);

    expect(gaia.createWorkflow).toHaveBeenCalledWith(
      {
        title: "New Flow",
        prompt: "Desc",
        trigger_config: { type: "manual", enabled: true },
        delivery: "now",
      },
      ctx,
    );
    expect(result).toContain("✅ Workflow created!");
    expect(result).toContain("New Flow");
    expect(result).not.toContain("BotWorkflow");
  });
});

describe("handleWorkflowDelete", () => {
  it("returns success message on delete", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.deleteWorkflow).mockResolvedValue(undefined as never);

    const result = await handleWorkflowDelete(gaia, "wf-1", ctx);

    expect(gaia.deleteWorkflow).toHaveBeenCalledWith("wf-1", ctx);
    expect(result).toContain("✅");
    expect(result).toContain("deleted");
  });
});

// ---------------------------------------------------------------------------
// Task list handlers
// ---------------------------------------------------------------------------

describe("handleTodoList", () => {
  it("returns formatted todo list on success", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listTodos).mockResolvedValue({
      data: [
        serverTodo({ id: "t-1", title: "Buy milk" }),
        serverTodo({ id: "t-2", title: "Read book", completed: true }),
      ],
    } as never);

    const result = await handleTodoList(gaia, ctx);

    expect(gaia.listTodos).toHaveBeenCalledWith(ctx, { completed: undefined });
    expect(result).toContain("Buy milk");
    expect(result).toContain("Read book");
  });

  it("passes completed filter when provided", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listTodos).mockResolvedValue({ data: [] } as never);

    await handleTodoList(gaia, ctx, true);

    expect(gaia.listTodos).toHaveBeenCalledWith(ctx, { completed: true });
  });

  it("returns error on API failure", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listTodos).mockRejectedValue(new Error("timeout"));

    const result = await handleTodoList(gaia, ctx);

    expect(result).toBe(
      "GAIA is having trouble right now. Try again in a minute.",
    );
  });
});

describe("handleTodoCreate", () => {
  it("returns created todo with check emoji", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.createTodo).mockResolvedValue(
      serverTodo({ id: "t-new", title: "Finish tests" }),
    );

    const result = await handleTodoCreate(gaia, "Finish tests", ctx);

    expect(gaia.createTodo).toHaveBeenCalledWith(
      { title: "Finish tests", priority: undefined, description: undefined },
      ctx,
    );
    expect(result).toContain("✅");
    expect(result).toContain("Finish tests");
  });

  it("passes priority and description when provided", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.createTodo).mockResolvedValue(
      serverTodo({ id: "t-x", title: "Urgent task", priority: "high" }),
    );

    await handleTodoCreate(gaia, "Urgent task", ctx, {
      priority: "high",
      description: "Very important",
    });

    expect(gaia.createTodo).toHaveBeenCalledWith(
      { title: "Urgent task", priority: "high", description: "Very important" },
      ctx,
    );
  });

  it("answers a 401 with the one fixed line", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.createTodo).mockRejectedValue({ response: { status: 401 } });

    const result = await handleTodoCreate(gaia, "Task", ctx);

    expect(result).toBe(
      "GAIA is having trouble right now. Try again in a minute.",
    );
  });
});

describe("handleTodoComplete", () => {
  it("returns completion message with todo title", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.completeTodo).mockResolvedValue({
      id: "t-1",
      title: "Buy groceries",
      completed: true,
    } as never);

    const result = await handleTodoComplete(gaia, "t-1", ctx);

    expect(gaia.completeTodo).toHaveBeenCalledWith("t-1", ctx);
    expect(result).toContain("✅");
    expect(result).toContain("Buy groceries");
  });
});

describe("handleTodoDelete", () => {
  it("returns success message on delete", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.deleteTodo).mockResolvedValue(undefined as never);

    const result = await handleTodoDelete(gaia, "t-1", ctx);

    expect(gaia.deleteTodo).toHaveBeenCalledWith("t-1", ctx);
    expect(result).toContain("✅");
    expect(result).toContain("deleted");
  });
});

// ---------------------------------------------------------------------------
// Conversation handlers
// ---------------------------------------------------------------------------

describe("handleConversationList", () => {
  it("lists each conversation with the link the server built", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listConversations).mockResolvedValue({
      conversations: [
        {
          conversation_id: "c-1",
          url: "https://heygaia.io/c/c-1",
          description: "Work chat",
        },
      ],
    } as never);

    const result = await handleConversationList(gaia, ctx);

    expect(gaia.listConversations).toHaveBeenCalledWith(ctx, {
      page: 1,
      limit: 5,
    });
    expect(result).toContain("Work chat");
    expect(result).toContain("https://heygaia.io/c/c-1");
  });

  it("passes page parameter", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.listConversations).mockResolvedValue({
      conversations: [],
    } as never);

    await handleConversationList(gaia, ctx, 3);

    expect(gaia.listConversations).toHaveBeenCalledWith(ctx, {
      page: 3,
      limit: 5,
    });
  });
});

describe("helpCommand", () => {
  it("links to the instance the bot serves, not heygaia.io", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.getFrontendUrl).mockReturnValue("https://gaia.example.com");
    const sendCard = vi.fn().mockResolvedValue({});
    const target = { sendCard } as unknown as CardTarget;

    await helpCommand.execute({ gaia, target, ctx, args: {} });

    const card = sendCard.mock.calls[0]?.[0] as Card;
    const urls = linkActions(card).map((link) => link.url);
    expect(urls).toContain("https://gaia.example.com");
    expect(urls).not.toContain("https://heygaia.io");
  });
});

describe("handleNewConversation", () => {
  it("resets session and returns confirmation message", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.resetSession).mockResolvedValue({
      success: true,
      conversation_id: "c1",
      deleted_temporary: false,
    });

    const result = await handleNewConversation(gaia, ctx);

    expect(gaia.resetSession).toHaveBeenCalledWith(
      "telegram",
      "user-42",
      "chan-1",
      undefined,
    );
    expect(result).toContain("new conversation");
    expect(result).toContain("previous conversation");
  });

  it("says a temporary chat it left is deleted, not saved", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.resetSession).mockResolvedValue({
      success: true,
      conversation_id: "c2",
      deleted_temporary: true,
    });

    const result = await handleNewConversation(gaia, ctx);

    expect(result).toContain("temporary chat is over");
    expect(result).toContain("Messages here in Telegram stay");
    expect(result).not.toContain("saved");
  });

  it.each([
    { rawText: undefined, args: {}, kind: "without_memory" },
    { rawText: "memory", args: {}, kind: "with_memory" },
    { rawText: undefined, args: { memory: true }, kind: "with_memory" },
    { rawText: "hello", args: {}, kind: "without_memory" },
  ])(
    "/temporary $rawText $args starts a chat $kind",
    async ({ rawText, args, kind }) => {
      const gaia = makeGaia();
      vi.mocked(gaia.resetSession).mockResolvedValue({
        success: true,
        conversation_id: "c3",
        deleted_temporary: false,
      });
      const target = { sendEphemeral: vi.fn() } as unknown as CardTarget;

      await temporaryCommand.execute({ gaia, target, ctx, args, rawText });

      expect(gaia.resetSession).toHaveBeenCalledExactlyOnceWith(
        "telegram",
        "user-42",
        "chan-1",
        undefined,
        kind,
      );
      expect(target.sendEphemeral).toHaveBeenCalledExactlyOnceWith(
        expect.stringContaining("Temporary chat started"),
      );
    },
  );

  it("returns failure message on error (no error propagation)", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.resetSession).mockRejectedValue(
      new Error("Connection lost"),
    );

    const result = await handleNewConversation(gaia, ctx);

    expect(result).toBe(
      "GAIA is having trouble right now. Try again in a minute.",
    );
  });

  it("an unlinked account's /new is a failed command naming why, and tells the user to link", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.resetSession).mockRejectedValue(
      new GaiaApiError("API error: 401", 401, {
        message: "This platform account is not linked to a GAIA account.",
        code: "BOT_ACCOUNT_NOT_LINKED",
      }),
    );

    let reply = "";
    const [event] = await captureBotEvents("command", () =>
      withWideEvent("command", { platform: "telegram" }, async () => {
        reply = await handleNewConversation(gaia, ctx);
      }),
    );

    expect(event).toMatchObject({
      outcome: "failed",
      reason: "account_not_linked",
      http_status: 401,
      error_code: "BOT_ACCOUNT_NOT_LINKED",
    });
    expect(event.errors).toEqual([
      expect.objectContaining({
        msg: "reset_session_failed",
        error_type: "GaiaApiError",
        http_status: 401,
        error_code: "BOT_ACCOUNT_NOT_LINKED",
      }),
    ]);
    expect(reply).toContain("Telegram account isn't linked to GAIA");
    expect(reply).toContain("/auth");
  });
});

// ---------------------------------------------------------------------------
// dispatchTodoSubcommand
// ---------------------------------------------------------------------------

describe("dispatchTodoSubcommand", () => {
  let gaia: ReturnType<typeof makeGaia>;

  beforeEach(() => {
    gaia = makeGaia();
    vi.mocked(gaia.listTodos).mockResolvedValue({ data: [] } as never);
    vi.mocked(gaia.createTodo).mockResolvedValue(
      serverTodo({ id: "t-new", title: "New task" }),
    );
    vi.mocked(gaia.completeTodo).mockResolvedValue({
      id: "t-1",
      title: "Done task",
      completed: true,
    } as never);
    vi.mocked(gaia.deleteTodo).mockResolvedValue(undefined as never);
  });

  it("routes 'list' to handleTodoList", async () => {
    await dispatchTodoSubcommand(gaia, ctx, "list", []);
    expect(gaia.listTodos).toHaveBeenCalled();
  });

  it("routes 'add' with title to handleTodoCreate", async () => {
    await dispatchTodoSubcommand(gaia, ctx, "add", ["Buy", "milk"]);
    expect(gaia.createTodo).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Buy milk" }),
      ctx,
    );
  });

  it("returns usage hint when 'add' has no title", async () => {
    const result = await dispatchTodoSubcommand(gaia, ctx, "add", []);
    expect(result).toContain("Usage");
    expect(result).toContain("add");
    expect(gaia.createTodo).not.toHaveBeenCalled();
  });

  it("routes 'complete' with ID to handleTodoComplete", async () => {
    await dispatchTodoSubcommand(gaia, ctx, "complete", ["t-1"]);
    expect(gaia.completeTodo).toHaveBeenCalledWith("t-1", ctx);
  });

  it("returns usage hint when 'complete' has no ID", async () => {
    const result = await dispatchTodoSubcommand(gaia, ctx, "complete", []);
    expect(result).toContain("Usage");
    expect(gaia.completeTodo).not.toHaveBeenCalled();
  });

  it("routes 'delete' with ID to handleTodoDelete", async () => {
    await dispatchTodoSubcommand(gaia, ctx, "delete", ["t-2"]);
    expect(gaia.deleteTodo).toHaveBeenCalledWith("t-2", ctx);
  });

  it("returns usage hint when 'delete' has no ID", async () => {
    const result = await dispatchTodoSubcommand(gaia, ctx, "delete", []);
    expect(result).toContain("Usage");
    expect(gaia.deleteTodo).not.toHaveBeenCalled();
  });

  it("returns full help for unknown subcommand", async () => {
    const result = await dispatchTodoSubcommand(gaia, ctx, "unknown", []);
    expect(result).toContain("/todo");
  });
});

// ---------------------------------------------------------------------------
// dispatchWorkflowSubcommand
// ---------------------------------------------------------------------------

describe("dispatchWorkflowSubcommand", () => {
  let gaia: ReturnType<typeof makeGaia>;

  beforeEach(() => {
    gaia = makeGaia();
    vi.mocked(gaia.listWorkflows).mockResolvedValue({ workflows: [] } as never);
    vi.mocked(gaia.getWorkflow).mockResolvedValue(
      serverWorkflow({ id: "wf-1", title: "Flow" }),
    );
    vi.mocked(gaia.executeWorkflow).mockResolvedValue({
      execution_id: "exec-1",
      message: "Workflow execution started",
    });
    vi.mocked(gaia.deleteWorkflow).mockResolvedValue(undefined as never);
  });

  it("routes 'list' to handleWorkflowList", async () => {
    await dispatchWorkflowSubcommand(gaia, ctx, "list", []);
    expect(gaia.listWorkflows).toHaveBeenCalled();
  });

  it("routes 'get' with ID to handleWorkflowGet", async () => {
    await dispatchWorkflowSubcommand(gaia, ctx, "get", ["wf-1"]);
    expect(gaia.getWorkflow).toHaveBeenCalledWith("wf-1", ctx);
  });

  it("returns usage hint when 'get' has no ID", async () => {
    const result = await dispatchWorkflowSubcommand(gaia, ctx, "get", []);
    expect(result).toContain("Usage");
    expect(gaia.getWorkflow).not.toHaveBeenCalled();
  });

  it("routes 'execute' with ID to handleWorkflowExecute", async () => {
    await dispatchWorkflowSubcommand(gaia, ctx, "execute", ["wf-1"]);
    expect(gaia.executeWorkflow).toHaveBeenCalledWith("wf-1", ctx);
  });

  it("returns usage hint when 'execute' has no ID", async () => {
    const result = await dispatchWorkflowSubcommand(gaia, ctx, "execute", []);
    expect(result).toContain("Usage");
    expect(gaia.executeWorkflow).not.toHaveBeenCalled();
  });

  it("routes 'delete' with ID to handleWorkflowDelete", async () => {
    await dispatchWorkflowSubcommand(gaia, ctx, "delete", ["wf-2"]);
    expect(gaia.deleteWorkflow).toHaveBeenCalledWith("wf-2", ctx);
  });

  it("returns usage hint when 'delete' has no ID", async () => {
    const result = await dispatchWorkflowSubcommand(gaia, ctx, "delete", []);
    expect(result).toContain("Usage");
    expect(gaia.deleteWorkflow).not.toHaveBeenCalled();
  });

  it("returns full workflow help for unknown subcommand", async () => {
    const result = await dispatchWorkflowSubcommand(gaia, ctx, "unknown", []);
    expect(result).toContain("/workflow");
  });
});

describe("stopCommand", () => {
  const dmCtx: CommandContext = { ...ctx, isDm: true };

  it("stops the conversation's work and keeps the session (regression: /stop reset it)", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.stopConversation).mockResolvedValue(undefined as never);
    const sendEphemeral = vi.fn().mockResolvedValue({});
    const target = { sendEphemeral } as unknown as CardTarget;

    await stopCommand.execute({ gaia, target, ctx: dmCtx, args: {} });

    expect(gaia.stopConversation).toHaveBeenCalledWith(
      "telegram",
      "user-42",
      "chan-1",
      true,
    );
    expect(gaia.resetSession).not.toHaveBeenCalled();
    expect(sendEphemeral.mock.calls[0]?.[0]).not.toContain("new conversation");
  });

  it("an unlinked account's /stop is reported, not thrown", async () => {
    const gaia = makeGaia();
    vi.mocked(gaia.stopConversation).mockRejectedValue(
      new Error("Connection lost"),
    );
    const sendEphemeral = vi.fn().mockResolvedValue({});
    const target = { sendEphemeral } as unknown as CardTarget;

    await stopCommand.execute({ gaia, target, ctx, args: {} });

    expect(sendEphemeral.mock.calls[0]?.[0]).toBe(
      "GAIA is having trouble right now. Try again in a minute.",
    );
  });
});
