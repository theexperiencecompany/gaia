import { test } from "@e2e-dev/web";
import { expect } from "e2e";

// The dev seed writes "Sample todo 1..N" for the bypass user.
const SEEDED_TODOS = ["Sample todo 1", "Sample todo 2", "Sample todo 3"];

test.describe("todos", () => {
  for (const title of SEEDED_TODOS) {
    test(`renders ${title}`, async ({ app, screen }) => {
      await app.open("/todos");

      const item = screen.getByText(title, { exact: true }).first();
      // The list virtualizes, so later items only mount when scrolled to.
      await item.scrollIntoView();
      await expect(item).toBeVisible();
    });
  }
});
