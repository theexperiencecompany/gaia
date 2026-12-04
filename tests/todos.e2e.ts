import { expect } from "e2e";
import { test } from "./support/fixtures";
import { apiUrl } from "./support/flows/api";

interface TodoRecord {
  completed: boolean;
}

test.describe("todos", () => {
  test("deletes a todo and leaves its neighbor", async ({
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

    await target.tap();
    // Keyboard activation: the dev feedback toolbar floats over the sidebar
    // footer and intercepts the pointer, but not the focused button's Enter.
    await screen.getByRole("button", "Delete todo").press("Enter");
    await target.waitFor({ state: "hidden" });

    // Reopened: the deletion is the server's, not just this render's state.
    await app.open("/todos");

    await expect(neighbor).toBeVisible();
    await expect(target).toHaveCount(0);
  });

  test("completes a todo and it leaves the active list", async ({
    app,
    browser,
    request,
    screen,
    todo,
  }) => {
    await app.open("/todos");
    const target = screen.getByRole("button", `Open todo ${todo.title}`);
    await target.waitFor();

    const updated = browser.waitForResponse({
      method: "PUT",
      url: new RegExp(`/api/v1/todos/${todo.id}$`),
    });
    await screen.getByRole("checkbox", `Mark ${todo.title} complete`).tap();
    expect((await updated).status).toBeLessThan(400);

    await app.open("/todos");
    await expect(target).toHaveCount(0);

    // The server holds the completed state, not just this render.
    const [mine, neighbor] = await Promise.all([
      request.get(apiUrl(`/api/v1/todos/${todo.id}`)),
      request.get(apiUrl(`/api/v1/todos/${todo.neighborId}`)),
    ]);
    expect((await mine.json<TodoRecord>()).completed).toBe(true);
    expect((await neighbor.json<TodoRecord>()).completed).toBe(false);
  });
});
