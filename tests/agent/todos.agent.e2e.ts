import { test } from "@e2e-dev/web";
import { expect, unique } from "e2e";

/**
 * Authoring-only flow (`--tag agent`): records the agent's actions once a
 * locator assertion confirms them, so CI can replay it with no model calls.
 */
test.describe("todos", { tags: ["agent"] }, () => {
  test("the agent adds a todo", async ({ app, agent, screen }) => {
    const title = `Buy oat milk ${Date.now()}`;

    await app.open("/todos");
    await agent.act("add a todo named {title}", {
      params: { title: unique(title) },
    });

    await expect(
      screen.getByText(title, { exact: false }).first(),
    ).toBeVisible();
  });
});
