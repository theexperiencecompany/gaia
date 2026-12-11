import { expect } from "e2e";
import {
  planFor,
  readPlans,
  subscribeAndRecord,
  test,
} from "../support/flows/payments";

test.describe("checkout", { tags: ["payments"] }, () => {
  test("choosing a plan reaches the Dodo test checkout and records the session", async ({
    app,
    browser,
    freshAccount,
    request,
    screen,
  }) => {
    const yearly = planFor(await readPlans(request), "yearly");

    await app.open("/pricing");
    await screen.getByRole("tab", /Yearly/).tap();
    await expect(screen.getByText("Billed yearly")).toBeVisible();

    const subscribe = screen.getByRole("button", "Subscribe");
    await subscribeAndRecord(browser, freshAccount, yearly, () =>
      subscribe.tap(),
    );
  });
});
