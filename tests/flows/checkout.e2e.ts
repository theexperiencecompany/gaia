import { expect } from "e2e";
import {
  checkoutSessionsFor,
  expectDodoCheckout,
  planFor,
  readPlans,
  test,
} from "../support/flows/payments";

interface CheckoutSession {
  subscription_id: string;
  payment_link: string;
}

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

    const checkoutPage = browser.waitForResponse(
      /test\.checkout\.dodopayments\.com\/overlay\/session\//,
    );
    const sessionResponse = browser.waitForResponse(
      /\/api\/v1\/payments\/checkout-session/,
    );
    await screen.getByRole("button", "Subscribe").tap();

    const response = await sessionResponse;
    const payload = await response.text();
    expect(response.status, payload).toBe(200);
    const checkout = JSON.parse(payload) as CheckoutSession;
    expect(checkout.payment_link).toBe(
      `https://test.checkout.dodopayments.com/session/${checkout.subscription_id}`,
    );

    await expectDodoCheckout(browser, checkout.subscription_id);
    const loaded = await checkoutPage;
    expect(loaded.status).toBe(200);

    await expect
      .poll(
        () =>
          checkoutSessionsFor(freshAccount.userId).map((row) => row.session_id),
        { timeout: 15_000 },
      )
      .toContain(checkout.subscription_id);

    const recorded = checkoutSessionsFor(freshAccount.userId).find(
      (row) => row.session_id === checkout.subscription_id,
    );
    expect(recorded?.product_id).toBe(yearly.dodo_product_id);
  });
});
