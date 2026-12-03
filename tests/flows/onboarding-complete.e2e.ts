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

test.describe("onboarding completion", { tags: ["payments"] }, () => {
  test("a fresh account runs the wizard to the plan step and reaches the Dodo test checkout", async ({
    app,
    browser,
    freshAccount,
    request,
    screen,
  }) => {
    const monthly = planFor(await readPlans(request), "monthly");

    await app.open("/onboarding");

    const profession = screen.getByRole("button", "Engineering");
    await profession.waitFor({ timeout: 30_000 });
    await profession.tap();
    await screen.getByRole("button", "Continue").tap();

    const need = screen.getByRole("button", "Inbox out of control");
    await need.waitFor({ timeout: 30_000 });
    await need.tap();
    await screen.getByRole("button", "Continue").tap();

    const source = screen.getByRole("button", "Friend or colleague");
    await source.waitFor({ timeout: 30_000 });
    await source.tap();
    await screen.getByRole("button", "Continue").tap();

    const subscribe = screen.getByRole("button", "Subscribe");
    await subscribe.waitFor({ timeout: 60_000 });

    const checkoutPage = browser.waitForResponse(
      /test\.checkout\.dodopayments\.com\/overlay\/session\//,
    );
    const sessionResponse = browser.waitForResponse(
      /\/api\/v1\/payments\/checkout-session/,
    );
    await subscribe.tap();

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
    expect(recorded?.product_id).toBe(monthly.dodo_product_id);
  });
});
