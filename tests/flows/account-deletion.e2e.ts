import { randomUUID } from "node:crypto";
import { expect } from "e2e";
import { test } from "../support/fixtures";
import { apiUrl } from "../support/flows/api";

test.describe("account deletion", () => {
  // Release risk: a person locks themselves out, or restores to an empty account.
  test("locks the account, restores it, and the chats are still there", async ({
    account,
    app,
    browser,
    request,
    screen,
  }) => {
    const { headers } = account;
    const title = `Trip to Lisbon ${randomUUID().slice(0, 8)}`;
    const todo = await request.post(apiUrl("/api/v1/todos"), {
      headers,
      json: { title },
    });
    expect(todo.status).toBe(201);

    await app.open("/settings/account");
    await screen.getByRole("button", "Delete account").click();
    const dialog = screen.getByRole("dialog");
    await expect(
      dialog.getByText("In 14 days", { exact: false }),
    ).toBeVisible();
    await dialog.getByRole("button", "Delete account").click();

    await expect(
      screen.getByRole("heading", "Your account is being deleted"),
    ).toBeVisible();
    const refused = await request.get(apiUrl("/api/v1/todos"), { headers });
    expect(refused.status).toBe(403);
    expect((await refused.json<{ code: string }>()).code).toBe(
      "ACCOUNT_BEING_DELETED",
    );

    // Locked wherever they go next, not only on the page that deleted it.
    await app.open("/todos");
    await expect(
      screen.getByRole("heading", "Your account is being deleted"),
    ).toBeVisible();
    await browser.reload();
    await screen.getByRole("button", "Restore account").click();

    await expect(screen.getByText(title)).toBeVisible();
  });
});
