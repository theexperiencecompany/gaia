import { expect } from "e2e";
import {
  openCheckout,
  planFor,
  readPlans,
  subscriptionEvent,
  test,
} from "../support/flows/payments";
import { sendMessage, type View } from "../support/harness";
import { TURN_MS } from "../support/screen-flows";

// The wall's copy (apps/web/src/features/pricing/constants.ts): one for an
// account that never paid, one for a subscription that ended, one for a failed payment.
const NEVER_PAID = "GAIA is paid only";
const ENDED = "Your subscription ended";
const PAYMENT_FAILED = "Your last payment didn't go through";

test.describe("subscription", { tags: ["payments"] }, () => {
  test("a free account meets the wall in chat, and it lifts the moment the subscription activates", async ({
    app,
    browser,
    dodo,
    onboardedAccount,
    request,
    screen,
  }) => {
    const view: View = { app, browser, screen };
    const plan = planFor(await readPlans(request), "monthly");
    const wall = screen.getByRole("heading", NEVER_PAID);

    // A free account is walled on arrival; the composer behind it is unreachable.
    await app.open("/c");
    await wall.waitFor();
    await expect(screen.getByRole("button", "Close")).toHaveCount(0);
    await browser.keyboard.press("Escape");
    await expect(wall).toBeVisible();

    const checkout = await openCheckout(request, onboardedAccount);
    await dodo.deliver(
      subscriptionEvent(
        "subscription.active",
        { account: onboardedAccount, checkout, plan },
        new Date(),
      ),
    );

    // Same tab, no reload: the wall polls the subscription and takes itself down.
    await wall.waitFor({ state: "hidden", timeout: 30_000 });
    await sendMessage(view, "[[say:Pro is on.]]");
    await screen.getByText("Pro is on.").waitFor({ timeout: TURN_MS });
  });

  test("a cancelled subscription keeps Pro until it expires, then the wall says it ended", async ({
    app,
    browser,
    dodo,
    onboardedAccount,
    request,
    screen,
  }) => {
    const view: View = { app, browser, screen };
    const plan = planFor(await readPlans(request), "monthly");
    const subscription = {
      account: onboardedAccount,
      checkout: await openCheckout(request, onboardedAccount),
      plan,
    };
    await dodo.deliver(
      subscriptionEvent("subscription.active", subscription, new Date()),
    );

    // What Dodo sends when the customer cancels at period end from its portal.
    const periodEnd = new Date(Date.now() + 20 * 86_400_000);
    await dodo.deliver(
      subscriptionEvent("subscription.cancelled", subscription, new Date(), {
        cancel_at_next_billing_date: true,
        next_billing_date: periodEnd.toISOString(),
      }),
    );
    await app.open("/settings/subscription");
    await screen
      .getByText("Cancellation scheduled", { exact: false })
      .waitFor();

    // Cancelled at period end: still Pro, so chat still answers.
    await app.open("/c");
    await sendMessage(view, "[[say:Still here until the period ends.]]");
    await screen
      .getByText("Still here until the period ends.")
      .waitFor({ timeout: TURN_MS });

    await dodo.deliver(
      subscriptionEvent("subscription.expired", subscription, new Date(), {
        status: "expired",
        cancel_at_next_billing_date: true,
      }),
    );

    // Expired: walled again on arrival, with the copy for a returning customer.
    await app.open("/c");
    await screen.getByRole("heading", ENDED).waitFor();
    await expect(
      screen.getByRole("button", "Resubscribe to GAIA Pro"),
    ).toBeVisible();
  });

  // The wall used to cover the one page where a failed card can be changed.
  test("a failed payment leads to the plan page, and chat is back once it is paid", async ({
    app,
    browser,
    dodo,
    onboardedAccount,
    request,
    screen,
  }) => {
    const view: View = { app, browser, screen };
    const plan = planFor(await readPlans(request), "monthly");
    const subscription = {
      account: onboardedAccount,
      checkout: await openCheckout(request, onboardedAccount),
      plan,
    };
    await dodo.deliver(
      subscriptionEvent("subscription.active", subscription, new Date()),
    );
    await dodo.deliver(
      subscriptionEvent("subscription.on_hold", subscription, new Date(), {
        status: "on_hold",
      }),
    );

    await app.open("/c");
    const wall = screen.getByRole("heading", PAYMENT_FAILED);
    await wall.waitFor();
    await screen.getByRole("dialog").getByRole("button", "Fix payment").click();

    await screen.getByRole("button", "Update payment method").waitFor();
    await expect(wall).toHaveCount(0);

    // What Dodo sends once the missed payment goes through.
    await dodo.deliver(
      subscriptionEvent("subscription.active", subscription, new Date()),
    );
    await app.open("/c");
    await sendMessage(view, "[[say:Paid, and back.]]");
    await screen.getByText("Paid, and back.").waitFor({ timeout: TURN_MS });
  });
});
