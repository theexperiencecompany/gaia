import { expect } from "e2e";
import { test } from "./support/fixtures";
import { apiUrl } from "./support/flows/api";

interface TodoRecord {
  completed: boolean;
}

test.describe("todos", () => {
  test("deletes a todo and leaves its neighbor", async ({
    agent,
    app,
    screen,
    todo,
  }) => {
    await app.open("/todos");
    const target = screen.getByRole("button", `Open todo ${todo.title}`);
    const neighbor = screen.getByRole(
      "button",
      `Open todo ${todo.neighborTitle}`,
    );
    await target.waitFor();
    await neighbor.waitFor();

    await agent.act("Open the todo titled {title} and delete it.", {
      params: { title: todo.title },
    });
    await target.waitFor({ state: "hidden" });

    // Reopened: the deletion is the server's, not just this render's state.
    await app.open("/todos");

    await expect(neighbor).toBeVisible();
    await expect(target).toHaveCount(0);
  });

  test("completes a todo and leaves its neighbor active", async ({
    account,
    agent,
    app,
    request,
    screen,
    todo,
  }) => {
    await app.open("/todos");
    const target = screen.getByRole("button", `Open todo ${todo.title}`);
    const neighbor = screen.getByRole(
      "button",
      `Open todo ${todo.neighborTitle}`,
    );
    await target.waitFor();

    await agent.act(
      "Mark the todo titled {title} as complete, then wait until it has left the list.",
      { params: { title: todo.title } },
    );

    await app.open("/todos");

    await expect(target).toHaveCount(0);
    await expect(neighbor).toBeVisible();
    // The server holds the completed state, not just this render.
    const read = (id: string) =>
      request.get(apiUrl(`/api/v1/todos/${id}`), { headers: account.headers });
    const [mine, other] = await Promise.all([
      read(todo.id),
      read(todo.neighborId),
    ]);
    expect((await mine.json<TodoRecord>()).completed).toBe(true);
    expect((await other.json<TodoRecord>()).completed).toBe(false);
  });

  test("completing a todo takes it off the list and updates the counts without a reload", async ({
    app,
    screen,
    todo,
  }) => {
    await app.open("/todos");
    const row = screen.getByRole("button", `Open todo ${todo.title}`);
    await row.waitFor();
    await screen.getByRole("button", "Inbox 2").waitFor();

    await screen.getByRole("checkbox", `Mark ${todo.title} complete`).tap();

    await expect(row).toHaveCount(0);
    await expect(
      screen.getByRole("button", `Open todo ${todo.neighborTitle}`),
    ).toBeVisible();
    await expect(screen.getByRole("button", "Inbox 1")).toBeVisible();
    await expect(screen.getByRole("button", "Completed 1")).toBeVisible();
  });

  test("a todo completed from its open sidebar can be reopened from that sidebar", async ({
    account,
    app,
    request,
    screen,
    todo,
  }) => {
    await app.open("/todos");
    const row = screen.getByRole("button", `Open todo ${todo.title}`);
    await row.tap();
    // The open sidebar carries its own checkbox beside the row's.
    const checkbox = screen.getByRole(
      "checkbox",
      `Mark ${todo.title} complete`,
    );
    await expect(checkbox).toHaveCount(2);

    await checkbox.last().tap();
    await expect(row).toHaveCount(0);

    await checkbox.last().tap();
    await expect(row).toBeVisible();
    const read = await request.get(apiUrl(`/api/v1/todos/${todo.id}`), {
      headers: account.headers,
    });
    expect((await read.json<TodoRecord>()).completed).toBe(false);
  });

  test("reopening a todo takes it off the Completed view without a reload", async ({
    account,
    app,
    request,
    screen,
    todo,
  }) => {
    const completed = await request.put(apiUrl(`/api/v1/todos/${todo.id}`), {
      json: { completed: true },
      headers: account.headers,
    });
    expect(completed.status).toBe(200);

    await app.open("/todos/completed");
    const row = screen.getByRole("button", `Open todo ${todo.title}`);
    await row.waitFor();

    await screen.getByRole("checkbox", `Mark ${todo.title} complete`).tap();

    await expect(row).toHaveCount(0);
    await expect(screen.getByRole("button", "Completed 0")).toBeVisible();
  });
});
