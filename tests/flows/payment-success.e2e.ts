import type { ErrorEnvelope } from "@gaia/shared/api/generated";
import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";
import {
  checkoutSessionsFor,
  deleteProcessedWebhooks,
  openCheckout,
  planFor,
  postDodoWebhook,
  readPlans,
  type SubscriptionStatus,
  subscriptionEvent,
  subscriptionsFor,
  test,
} from "../support/flows/payments";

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

    const checkout = await openCheckout(request, freshAccount);
    const now = new Date();
    const payload = subscriptionEvent(
      "subscription.active",
      { account: freshAccount, checkout, plan: monthly },
      now,
    );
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
