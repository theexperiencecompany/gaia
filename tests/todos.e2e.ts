import { test } from "@e2e-dev/web";
import { expect } from "e2e";

/**
 * Deterministic coverage of the seeded todo list, the same contract as
 * `apps/web/e2e/todos.spec.ts`. No model call: the dev seed writes
 * "Sample todo 1..N" for the bypass user.
 */
test.describe("todos", () => {
  test("renders every seeded todo", async ({ app, screen }) => {
    await app.open("/todos");

    for (const title of ["Sample todo 1", "Sample todo 2", "Sample todo 3"]) {
      const item = screen.getByText(title, { exact: true }).first();
      // The list virtualizes, so later items only mount when scrolled to.
      await item.scrollIntoView();
      await expect(item).toBeVisible();
    }
  });
});
