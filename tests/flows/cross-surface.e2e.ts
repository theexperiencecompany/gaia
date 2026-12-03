import { execFileSync } from "node:child_process";
import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";
import {
  devUser,
  SIM_ENABLED,
  sendMessage,
  type View,
} from "../support/harness";
import { askBefore, conversationIdOf } from "../support/screen-fixtures";

/**
 * A todo made in chat is the same record the todos page opens, and the workflow
 * the todo's page generates reports its outcome to the open page. The scripted
 * model cannot write a GeneratedWorkflow, so the honest outcome under sim is
 * failure; this pins that the failure is what the page shows.
 */

const TURN_MS = 90_000;
const CONVERSATION_URL = /\/c\/[0-9a-f-]{36}/;

interface TodoList {
  data: { id: string; title: string }[];
}

interface WorkflowList {
  workflows: { id: string; title: string }[];
}

const todoSearch = (title: string): string =>
  apiUrl(`/api/v1/todos?q=${encodeURIComponent(title)}&mode=text&per_page=10`);

const MONGO_URI =
  process.env.E2E_MONGO_URI ??
  `mongodb://localhost:27017/${process.env.MONGO_DB_NAME ?? "GAIA"}`;

/**
 * A failed generation leaves an empty workflow row the todo never links, and
 * `GET /workflows` excludes todo workflows, so its collection is the only way to
 * find it. Delete only this run's title.
 */
function orphanTodoWorkflowCount(title: string): number {
  const workflowTitle = `Todo: ${title}`;
  const script = `
    const user = db.users.findOne({ email: ${JSON.stringify(devUser())} });
    if (!user) throw new Error("no dev user");
    print(db.workflows.countDocuments({ user_id: String(user._id), title: ${JSON.stringify(workflowTitle)} }));`;
  return Number(
    execFileSync("mongosh", [MONGO_URI, "--quiet", "--eval", script])
      .toString()
      .trim(),
  );
}

function deleteOrphanTodoWorkflow(title: string): void {
  const workflowTitle = `Todo: ${title}`;
  const script = `
    const user = db.users.findOne({ email: ${JSON.stringify(devUser())} });
    if (!user) throw new Error("no dev user");
    db.workflows.deleteMany({ user_id: String(user._id), title: ${JSON.stringify(workflowTitle)} });
    print("ok");`;
  execFileSync("mongosh", [MONGO_URI, "--quiet", "--eval", script]);
}

test.describe("cross-surface", {
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 4 * TURN_MS,
}, () => {
  test.beforeEach(async () => askBefore([]));

  test("a todo created in chat is listed and reports its workflow generation outcome", async ({
    app,
    browser,
    request,
    screen,
  }) => {
    const view: View = { app, browser, screen };
    const title = `cross-surface ${Date.now().toString(36)}`;
    let conversationId: string | undefined;

    try {
      await app.open("/c");
      await sendMessage(
        view,
        `[[tool:create_todo {"title":"${title}"}]] [[say:Todo made.]]`,
      );
      await expect(browser).toHaveURL(CONVERSATION_URL, {
        timeout: TURN_MS,
      });
      conversationId = conversationIdOf(await browser.url());
      await screen
        .getByText("Todo made.", { exact: false })
        .waitFor({ timeout: TURN_MS });
      // The reply streams before the tool finishes, so the record is the proof
      // the chat turn completed; the page then opens onto it.
      await expect
        .poll(
          async () => {
            const response = await request.get(todoSearch(title));
            if (response.status !== 200) return null;
            const { data } = await response.json<TodoList>();
            return data.find((todo) => todo.title === title)?.id ?? null;
          },
          { timeout: TURN_MS },
        )
        .not.toBeNull();

      await app.open("/todos");
      const openTodo = screen.getByRole("button", {
        name: `Open todo ${title}`,
        exact: false,
      });
      await expect(
        openTodo,
        "the todo created in chat is on the todos page",
      ).toBeVisible({ timeout: TURN_MS });
      await openTodo.click();
      await screen
        .getByRole("heading", { level: 1, name: title, exact: false })
        .waitFor({ timeout: TURN_MS });
      await screen
        .getByText("Suggested Workflow", { exact: false })
        .waitFor({ timeout: TURN_MS });

      await screen
        .getByRole("button", { name: "Generate Workflow", exact: false })
        .click();
      await screen
        .getByText("Generating...", { exact: false })
        .waitFor({ timeout: TURN_MS });
      await screen
        .getByRole("button", { name: "Regenerate", exact: true })
        .or(screen.getByText("Generation failed. Try again?", { exact: false }))
        .waitFor({ timeout: TURN_MS });

      await expect(
        screen.getByRole("heading", { level: 1, name: title, exact: false }),
      ).toBeVisible();
      await expect(
        screen
          .getByRole("button", { name: "Regenerate", exact: true })
          .or(
            screen.getByText("Generation failed. Try again?", { exact: false }),
          ),
        "the worker's failed generation is the outcome the open todo shows",
      ).toBeVisible();
      await expect(
        screen.getByText("Generating...", { exact: false }),
      ).toHaveCount(0);
      expect(
        orphanTodoWorkflowCount(title),
        "a failed generation leaves no workflow row",
      ).toBe(0);
    } finally {
      const listed = await request.get(apiUrl("/api/v1/workflows"));
      if (listed.status >= 200 && listed.status < 300) {
        const { workflows } = await listed.json<WorkflowList>();
        for (const workflow of workflows) {
          if (workflow.title === `Todo: ${title}`) {
            await request.delete(apiUrl(`/api/v1/workflows/${workflow.id}`));
          }
        }
      }
      deleteOrphanTodoWorkflow(title);
      const todos = await request.get(todoSearch(title));
      if (todos.status >= 200 && todos.status < 300) {
        const { data } = await todos.json<TodoList>();
        for (const todo of data) {
          if (todo.title === title) {
            await request.delete(apiUrl(`/api/v1/todos/${todo.id}`));
          }
        }
      }
      if (conversationId) {
        await request.delete(apiUrl(`/api/v1/conversations/${conversationId}`));
      }
    }
  });
});
