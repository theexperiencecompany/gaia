import { test } from "@e2e-dev/web";
import { expect, unique } from "e2e";

/**
 * Authoring-only flow (`--tag agent`): records the agent's actions once a
 * locator assertion confirms them, so CI can replay it with no model calls.
 */
test.describe("todos", () => {
  test("the agent adds a todo", async ({ app, agent, screen }) => {
    const title = `Buy oat milk ${Date.now()}`;

    await app.open("/todos");

    // A root-level Dismiss control mounts a moment after load. Wait for it
    // before the step so it is part of the starting screen, not a delta the
    // recording has to see again on replay.
    await screen.getByRole("button", { name: "Add Task" }).tap();
    await expect(screen.getByRole("dialog")).toBeVisible();
    await expect(screen.getByRole("button", { name: "Dismiss" })).toBeVisible();

    await agent.act(
      "Type {title} into the open create todo dialog's Title field. Leave the dialog open and do not submit it.",
      { params: { title: unique(title) } },
    );

    await screen
      .getByRole("dialog")
      .getByRole("button", { name: /^Add Task/ })
      .tap();

    await expect(
      screen.getByText(title, { exact: false }).first(),
    ).toBeVisible();
  });
});
