/**
 * Shared command handlers for all bot platforms.
 *
 * Each handler: calls GaiaClient -> formats the result -> returns a string.
 * Bot adapters become thin wrappers: extract platform args -> call handler -> reply.
 *
 * All handlers catch API failures through reportCommandFailure, which records
 * the failure on the command's wide event and returns the user-facing text,
 * so bot code doesn't need its own try/catch. The returned string is always
 * safe to send directly to the user.
 *
 * To add a new command:
 * 1. Add the API method to GaiaClient (api/index.ts)
 * 2. Add a formatter if needed (formatters.ts)
 * 3. Add a handler here following the same pattern
 * 4. Import and call it from each bot's command adapter
 */
import type { CreateWorkflowRequest, Priority } from "../../api/generated";
import type { GaiaClient } from "../api";
import type { CommandContext } from "../types";
import { recordBotFailure } from "./failure-reasons";
import {
  COMMAND_HELP,
  formatBotError,
  formatConversationList,
  formatTodo,
  formatTodoList,
  formatWorkflow,
  formatWorkflowList,
} from "./formatters";
import { PLATFORM_DISPLAY_NAMES } from "./text";

/**
 * A workflow created from a chat command delivers its runs to the chat it was
 * asked for in: the user is on that platform, and the command has no option to
 * choose otherwise. They can change it from the workflow afterwards.
 */
const BOT_WORKFLOW_DELIVERY = "now" satisfies CreateWorkflowRequest["delivery"];

/**
 * Records a command's caught API failure on its wide event (reason, HTTP status,
 * API error code) and returns the reply for the user.
 */
export function reportCommandFailure(
  operation: string,
  error: unknown,
  ctx: CommandContext,
): string {
  recordBotFailure(`${operation}_failed`, error, { operation });
  return formatBotError(error, ctx.platform);
}

export async function handleWorkflowList(
  gaia: GaiaClient,
  ctx: CommandContext,
): Promise<string> {
  try {
    const response = await gaia.listWorkflows(ctx);
    return formatWorkflowList(response.workflows);
  } catch (error: unknown) {
    return reportCommandFailure("list_workflows", error, ctx);
  }
}

export async function handleWorkflowExecute(
  gaia: GaiaClient,
  workflowId: string,
  ctx: CommandContext,
): Promise<string> {
  try {
    const response = await gaia.executeWorkflow(workflowId, ctx);
    return `✅ Workflow execution started!\nExecution ID: ${response.execution_id}`;
  } catch (error: unknown) {
    return reportCommandFailure("execute_workflow", error, ctx);
  }
}

export async function handleTodoList(
  gaia: GaiaClient,
  ctx: CommandContext,
  completed?: boolean,
): Promise<string> {
  try {
    const response = await gaia.listTodos(ctx, { completed });
    return formatTodoList(response.data);
  } catch (error: unknown) {
    return reportCommandFailure("list_todos", error, ctx);
  }
}

export async function handleTodoCreate(
  gaia: GaiaClient,
  title: string,
  ctx: CommandContext,
  options?: { priority?: Priority; description?: string },
): Promise<string> {
  try {
    const todo = await gaia.createTodo(
      {
        title,
        priority: options?.priority,
        description: options?.description,
      },
      ctx,
    );
    return `✅ Todo created!\n\n${formatTodo(todo)}`;
  } catch (error: unknown) {
    return reportCommandFailure("create_todo", error, ctx);
  }
}

export async function handleTodoComplete(
  gaia: GaiaClient,
  todoId: string,
  ctx: CommandContext,
): Promise<string> {
  try {
    const todo = await gaia.completeTodo(todoId, ctx);
    return `✅ Todo marked as complete: ${todo.title}`;
  } catch (error: unknown) {
    return reportCommandFailure("complete_todo", error, ctx);
  }
}

export async function handleConversationList(
  gaia: GaiaClient,
  ctx: CommandContext,
  page = 1,
): Promise<string> {
  try {
    const response = await gaia.listConversations(ctx, { page, limit: 5 });
    return formatConversationList(response.conversations);
  } catch (error: unknown) {
    return reportCommandFailure("list_conversations", error, ctx);
  }
}

export async function handleWorkflowGet(
  gaia: GaiaClient,
  workflowId: string,
  ctx: CommandContext,
): Promise<string> {
  try {
    const response = await gaia.getWorkflow(workflowId, ctx);
    return formatWorkflow(response);
  } catch (error: unknown) {
    return reportCommandFailure("get_workflow", error, ctx);
  }
}

/** Creates a workflow the user runs on demand; the instructions become its prompt. */
export async function handleWorkflowCreate(
  gaia: GaiaClient,
  title: string,
  instructions: string,
  ctx: CommandContext,
): Promise<string> {
  try {
    const workflow = await gaia.createWorkflow(
      {
        title,
        prompt: instructions,
        trigger_config: { type: "manual", enabled: true },
        delivery: BOT_WORKFLOW_DELIVERY,
      },
      ctx,
    );
    return `✅ Workflow created!\n\n${formatWorkflow(workflow)}`;
  } catch (error: unknown) {
    return reportCommandFailure("create_workflow", error, ctx);
  }
}

export async function handleTodoDelete(
  gaia: GaiaClient,
  todoId: string,
  ctx: CommandContext,
): Promise<string> {
  try {
    await gaia.deleteTodo(todoId, ctx);
    return "✅ Todo deleted successfully";
  } catch (error: unknown) {
    return reportCommandFailure("delete_todo", error, ctx);
  }
}

export async function dispatchTodoSubcommand(
  gaia: GaiaClient,
  ctx: CommandContext,
  subcommand: string,
  args: string[],
): Promise<string> {
  switch (subcommand) {
    case "list":
      return handleTodoList(gaia, ctx);
    case "add": {
      const title = args.join(" ");
      if (!title) return COMMAND_HELP.todoUsage.add;
      return handleTodoCreate(gaia, title, ctx);
    }
    case "complete": {
      if (!args[0]) return COMMAND_HELP.todoUsage.complete;
      return handleTodoComplete(gaia, args[0], ctx);
    }
    case "delete": {
      if (!args[0]) return COMMAND_HELP.todoUsage.delete;
      return handleTodoDelete(gaia, args[0], ctx);
    }
    default:
      return COMMAND_HELP.todo;
  }
}

export async function handleWorkflowDelete(
  gaia: GaiaClient,
  workflowId: string,
  ctx: CommandContext,
): Promise<string> {
  try {
    await gaia.deleteWorkflow(workflowId, ctx);
    return "✅ Workflow deleted successfully";
  } catch (error: unknown) {
    return reportCommandFailure("delete_workflow", error, ctx);
  }
}

export async function dispatchWorkflowSubcommand(
  gaia: GaiaClient,
  ctx: CommandContext,
  subcommand: string,
  args: string[],
): Promise<string> {
  switch (subcommand) {
    case "list":
      return handleWorkflowList(gaia, ctx);
    case "get": {
      if (!args[0]) return COMMAND_HELP.workflowUsage.get;
      return handleWorkflowGet(gaia, args[0], ctx);
    }
    case "execute": {
      if (!args[0]) return COMMAND_HELP.workflowUsage.execute;
      return handleWorkflowExecute(gaia, args[0], ctx);
    }
    case "delete": {
      if (!args[0]) return COMMAND_HELP.workflowUsage.delete;
      return handleWorkflowDelete(gaia, args[0], ctx);
    }
    default:
      return COMMAND_HELP.workflow;
  }
}

/**
 * Starts a new conversation for the user, resetting bot session context while preserving the
 * previous conversation (still accessible from the web app) — for when context gets too long
 * or the topic changes completely. Returns a success message explaining that
 * the previous conversation is saved.
 */
export async function handleNewConversation(
  gaia: GaiaClient,
  ctx: CommandContext,
): Promise<string> {
  try {
    const { deleted_temporary } = await gaia.resetSession(
      ctx.platform,
      ctx.platformUserId,
      ctx.channelId,
      ctx.isDm,
    );
    if (deleted_temporary)
      return `Your temporary chat is over and GAIA is deleting its copy. Messages here in ${PLATFORM_DISPLAY_NAMES[ctx.platform]} stay until you delete them. What you send now is an ordinary chat again.`;
    return "Started a new conversation. Your previous conversation is saved and accessible from the GAIA web app.";
  } catch (error: unknown) {
    return reportCommandFailure("reset_session", error, ctx);
  }
}

/** Handles `/temporary`: starts a chat GAIA keeps no copy of; `memory` lets it read the user's memories. */
export async function handleTemporaryChat(
  gaia: GaiaClient,
  ctx: CommandContext,
  usesMemory: boolean,
): Promise<string> {
  try {
    await gaia.resetSession(
      ctx.platform,
      ctx.platformUserId,
      ctx.channelId,
      ctx.isDm,
      usesMemory ? "with_memory" : "without_memory",
    );
    const memory = usesMemory
      ? "GAIA can use your memories in it, but learns nothing new."
      : "GAIA doesn't use your memories in it and learns nothing new.";
    return `Temporary chat started. ${memory} GAIA deletes its copy when you send /new, or after an hour without messages. Messages here in ${PLATFORM_DISPLAY_NAMES[ctx.platform]} stay until you delete them, and anything GAIA does in your apps is real.`;
  } catch (error: unknown) {
    return reportCommandFailure("temporary_chat", error, ctx);
  }
}
