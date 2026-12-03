import { expect } from "e2e";
import { test } from "./support/fixtures";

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

  for (const [view, path] of [
    ["completed", "/todos/completed"],
    ["today", "/todos/today"],
  ] as const) {
    test(`the ${view} view mounts without a redirect`, async ({
      app,
      browser,
    }) => {
      const response = browser.waitForResponse({ method: "GET", url: path });
      await app.open(path);

      await expect(browser).toHaveURL(new RegExp(`${path}(\\?|#|$|/)`));
      expect((await response).status).toBeLessThan(400);
    });
  }
});
