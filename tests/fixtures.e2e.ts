import { expect } from "e2e";
import { test } from "./support/fixtures";

test.describe("fixtures", () => {
  test("the todo fixture seeds a todo the list renders", async ({
    app,
    screen,
    todo,
  }) => {
    await app.open("/todos");

    await expect(
      screen.getByRole("button", `Open todo ${todo.title}`),
    ).toBeVisible();
  });
});
