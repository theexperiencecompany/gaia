import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";
import {
  checkoutSessionsFor,
  deleteProcessedWebhooks,
  planFor,
  postDodoWebhook,
  readPlans,
  subscriptionsFor,
  test,
} from "../support/flows/payments";

interface CheckoutSession {
  subscription_id: string;
  payment_link: string;
  status: string;
}

interface SubscriptionStatus {
  is_subscribed: boolean;
  has_ever_subscribed: boolean;
  current_plan: { dodo_product_id: string } | null;
  subscription: {
    dodo_subscription_id: string;
    product_id: string | null;
    status: string;
  } | null;
}

interface ErrorEnvelope {
  code: string;
  message: string;
}

const TODO_SURFACE = apiUrl("/api/v1/todos");
const SUBSCRIPTION_STATUS = apiUrl("/api/v1/payments/subscription-status");

test.describe("payment success", { tags: ["payments"] }, () => {
  test("a signed subscription.active webhook activates the checkout's account exactly once", async ({
    freshAccount,
    request,
  }) => {
    const monthly = planFor(await readPlans(request), "monthly");
    const auth = { "X-Dev-User": freshAccount.email };

    const freeTodoRead = await request.get(TODO_SURFACE, { headers: auth });
    const freeRefusal = await freeTodoRead.json<ErrorEnvelope>();

    const sessionResponse = await request.post(
      apiUrl("/api/v1/payments/checkout-session"),
      {
        headers: auth,
        json: { billing_cycle: "monthly", source: "pricing_card" },
      },
    );
    const sessionBody = await sessionResponse.text();
    expect(sessionResponse.status, sessionBody).toBe(200);
    const checkout = JSON.parse(sessionBody) as CheckoutSession;
    expect(checkout.payment_link).toBe(
      `https://test.checkout.dodopayments.com/session/${checkout.subscription_id}`,
    );

    const now = new Date();
    const event = {
      business_id: "gaia-e2e",
      type: "subscription.active",
      timestamp: now.toISOString(),
      data: {
        subscription_id: checkout.subscription_id,
        product_id: monthly.dodo_product_id,
        customer: {
          customer_id: `cus_e2e_${freshAccount.userId}`,
          email: freshAccount.email,
          name: "E2E Payments",
        },
        billing: { country: "US" },
        status: "active",
        currency: monthly.currency,
        quantity: 1,
        recurring_pre_tax_amount: monthly.amount,
        payment_frequency_count: 1,
        payment_frequency_interval: "Month",
        subscription_period_count: 1,
        subscription_period_interval: "Month",
        created_at: now.toISOString(),
        metadata: { user_id: freshAccount.userId },
      },
    };
    const payload = JSON.stringify(event);
    const webhookId = `e2e-payment-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const timestampSeconds = Math.floor(now.getTime() / 1000);

    const delivered: string[] = [];
    try {
      delivered.push(webhookId);
      const first = await postDodoWebhook(
        request,
        payload,
        webhookId,
        timestampSeconds,
      );

      const readStatus = async (): Promise<SubscriptionStatus> => {
        const response = await request.get(SUBSCRIPTION_STATUS, {
          headers: auth,
        });
        if (response.status !== 200) {
          throw new Error(
            `GET subscription-status failed (${response.status}): ${await response.text()}`,
          );
        }
        return response.json<SubscriptionStatus>();
      };
      await expect
        .poll(async () => (await readStatus()).is_subscribed, {
          timeout: 30_000,
        })
        .toBe(true);
      const status = await readStatus();
      const proTodoRead = await request.get(TODO_SURFACE, { headers: auth });

      const replay = await postDodoWebhook(
        request,
        payload,
        webhookId,
        timestampSeconds,
      );
      const redeliveryId = `${webhookId}-again`;
      delivered.push(redeliveryId);
      const redelivery = await postDodoWebhook(
        request,
        payload,
        redeliveryId,
        timestampSeconds,
      );
      const subscriptions = subscriptionsFor(freshAccount.userId);

      expect(
        freeTodoRead.status,
        "a free account is refused the todo surface",
      ).toBe(402);
      expect(freeRefusal.code).toBe("subscription_required");

      expect(first.httpStatus, JSON.stringify(first.ack)).toBe(200);
      expect(first.ack.status).toBe("success");
      expect(first.ack.event_type).toBe("subscription.active");
      expect(first.ack.processing_status).toBe("processed");
      expect(first.ack.message).toBe("Subscription activated");

      expect(status.is_subscribed).toBe(true);
      expect(status.has_ever_subscribed).toBe(true);
      expect(status.subscription?.dodo_subscription_id).toBe(
        checkout.subscription_id,
      );
      expect(status.subscription?.status).toBe("active");
      expect(status.subscription?.product_id).toBe(monthly.dodo_product_id);
      expect(status.current_plan?.dodo_product_id).toBe(
        monthly.dodo_product_id,
      );

      expect(
        proTodoRead.status,
        "the paying account opens the todo surface a free one could not",
      ).toBe(200);

      expect(replay.httpStatus).toBe(200);
      expect(
        replay.ack.processing_status,
        "the same delivery is not replayed",
      ).toBe("ignored");
      expect(replay.ack.message).toBe("Webhook already processed");

      expect(redelivery.httpStatus).toBe(200);
      expect(redelivery.ack.processing_status).toBe("processed");
      expect(redelivery.ack.message).toBe("Subscription already in this state");

      expect(
        subscriptions.map((row) => row.dodo_subscription_id),
        "one subscription, not one per delivery",
      ).toEqual([checkout.subscription_id]);
      expect(subscriptions[0]?.status).toBe("active");
      await expect
        .poll(
          () =>
            checkoutSessionsFor(freshAccount.userId).map(
              (row) => row.session_id,
            ),
          { timeout: 30_000 },
        )
        .toContain(checkout.subscription_id);
    } finally {
      deleteProcessedWebhooks(delivered);
    }
  });
});
