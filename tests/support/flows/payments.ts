import { createHmac, randomUUID } from "node:crypto";
import type { Browser } from "@e2e-dev/web";
import { test as base } from "@e2e-dev/web";
import { type APIRequest, expect } from "e2e";
import {
  type Account,
  type AccountStage,
  removeAccount,
  signInFreshAccount,
} from "../fixtures";
import { mongosh } from "../mongo";
import { apiUrl } from "./api";

import type {
  CheckoutSession,
  CheckoutSessionRow,
  Plan,
  SubscriptionRow,
  WebhookAck,
  WebhookDelivery,
} from "./payments.types";

export type {
  CheckoutSession,
  CheckoutSessionRow,
  Plan,
  SubscriptionRow,
  SubscriptionStatus,
  WebhookDelivery,
} from "./payments.types";

/**
 * The payments stack the e2e suite drives: the real Dodo test checkout (no
 * payment is completed), a fresh dev user per test, and the Mongo rows the API
 * writes. The plan catalogue is seeded from the Dodo test products by
 * `apps/api/scripts/payment_setup.py`.
 */

function failure(step: string, detail: string): Error {
  return new Error(`${step}: ${detail}`);
}

export async function readPlans(request: APIRequest): Promise<Plan[]> {
  const response = await request.get(apiUrl("/api/v1/payments/plans"));
  expect(response.status, "GET /api/v1/payments/plans").toBe(200);
  const plans = await response.json<Plan[]>();
  expect(
    plans.length,
    "the plan catalogue is empty: seed it from the Dodo test products with `bash scripts/dev/infisical-run.sh bash -c 'cd apps/api && uv run --frozen --no-sync python scripts/payment_setup.py --apply --monthly-product-id pdt_0Nh7pGqJN6NkghMXnbHZC --yearly-product-id pdt_0Nh7pGuvf37vbW13hwinI'`",
  ).toBeGreaterThan(0);
  return plans;
}

export function planFor(plans: Plan[], duration: Plan["duration"]): Plan {
  const plan = plans.find(
    (candidate) =>
      candidate.plan_type === "pro" && candidate.duration === duration,
  );
  if (!plan) {
    throw failure(
      `no active ${duration} Pro plan`,
      "run scripts/payment_setup.py --apply against this stack",
    );
  }
  return plan;
}

/**
 * The checkout the API opened on Dodo test mode: the overlay's iframe points
 * at the overlay form of that session, on Dodo's test checkout host.
 */
async function expectDodoCheckout(
  browser: Browser,
  sessionId: string,
): Promise<void> {
  const iframeSource = () =>
    browser.evaluate(
      () =>
        document.querySelector<HTMLIFrameElement>("#dodo-checkout-iframe")
          ?.src ?? null,
    );
  await expect
    .poll(iframeSource, { timeout: 60_000 })
    .toContain(
      `https://test.checkout.dodopayments.com/overlay/session/${sessionId}`,
    );
  await browser
    .frameLocator("#dodo-checkout-iframe")
    .locator("body")
    .waitFor({ timeout: 60_000 });
}

/**
 * Click the plan's Subscribe button, then assert the whole path: the API's
 * session, the Dodo test overlay, the recorded Mongo row, and its product.
 */
export async function subscribeAndRecord(
  browser: Browser,
  freshAccount: Account,
  plan: Plan,
  subscribe: () => Promise<void>,
): Promise<void> {
  const checkoutPage = browser.waitForResponse(
    /test\.checkout\.dodopayments\.com\/overlay\/session\//,
  );
  const sessionResponse = browser.waitForResponse(
    /\/api\/v1\/payments\/checkout-session/,
  );
  await subscribe();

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
  expect(recorded?.product_id).toBe(plan.dodo_product_id);
}

export function checkoutSessionsFor(userId: string): CheckoutSessionRow[] {
  const script = `JSON.stringify(db.checkout_sessions.find({user_id: ${JSON.stringify(userId)}}).toArray())`;
  return JSON.parse(mongosh(script)) as CheckoutSessionRow[];
}

export function subscriptionsFor(userId: string): SubscriptionRow[] {
  const script = `JSON.stringify(db.subscriptions.find({user_id: ${JSON.stringify(userId)}}, {dodo_subscription_id: 1, user_id: 1, status: 1, product_id: 1}).toArray())`;
  return JSON.parse(mongosh(script)) as SubscriptionRow[];
}

/** The secret `payment_webhook_service` verifies with; the API reads the same Infisical secret. */
function paymentWebhookSecret(): string {
  const secret = process.env.DODO_WEBHOOK_PAYMENTS_SECRET;
  if (!secret) {
    throw failure(
      "DODO_WEBHOOK_PAYMENTS_SECRET is unset",
      "add it to the gitignored .env.e2e.local: infisical export --env=development --format=dotenv --silent | grep '^DODO_WEBHOOK_PAYMENTS_SECRET=' >> .env.e2e.local",
    );
  }
  return secret;
}

/**
 * Standard Webhooks v1: HMAC-SHA256 over `<id>.<timestamp>.<payload>` with the
 * base64 secret (after `whsec_`), sent as `v1,<base64 signature>`.
 */
function signWebhook(
  secret: string,
  webhookId: string,
  timestampSeconds: number,
  payload: string,
): string {
  const key = Buffer.from(secret.replace(/^whsec_/, ""), "base64");
  const signature = createHmac("sha256", key)
    .update(`${webhookId}.${timestampSeconds}.${payload}`)
    .digest("base64");
  return `v1,${signature}`;
}

/** POST one signed delivery to the route Dodo calls; the body is sent byte for byte as signed. */
export async function postDodoWebhook(
  request: APIRequest,
  payload: string,
  webhookId: string,
  timestampSeconds: number,
): Promise<WebhookDelivery> {
  const response = await request.post(
    apiUrl("/api/v1/payments/webhooks/dodo"),
    {
      headers: {
        "content-type": "application/json",
        "webhook-id": webhookId,
        "webhook-timestamp": String(timestampSeconds),
        "webhook-signature": signWebhook(
          paymentWebhookSecret(),
          webhookId,
          timestampSeconds,
          payload,
        ),
      },
      body: payload,
    },
  );
  return {
    httpStatus: response.status,
    ack: await response.json<WebhookAck>(),
  };
}

/** Open a Dodo test checkout for the account through the API, as the paywall's Subscribe does. */
export async function openCheckout(
  request: APIRequest,
  account: Account,
): Promise<CheckoutSession> {
  const response = await request.post(
    apiUrl("/api/v1/payments/checkout-session"),
    {
      headers: account.headers,
      json: { billing_cycle: "monthly", source: "pricing_card" },
    },
  );
  const body = await response.text();
  expect(response.status, body).toBe(200);
  const checkout = JSON.parse(body) as CheckoutSession;
  expect(checkout.payment_link).toBe(
    `https://test.checkout.dodopayments.com/session/${checkout.subscription_id}`,
  );
  return checkout;
}

/** The JSON body Dodo sends for one subscription event about a checkout this suite opened. */
export function subscriptionEvent(
  type: string,
  {
    account,
    checkout,
    plan,
  }: { account: Account; checkout: CheckoutSession; plan: Plan },
  at: Date,
  data: Record<string, unknown> = {},
): string {
  return JSON.stringify({
    business_id: "gaia-e2e",
    type,
    timestamp: at.toISOString(),
    data: {
      subscription_id: checkout.subscription_id,
      product_id: plan.dodo_product_id,
      customer: {
        customer_id: `cus_e2e_${account.userId}`,
        email: account.email,
        name: "E2E Payments",
      },
      billing: { country: "US" },
      status: "active",
      currency: plan.currency,
      quantity: 1,
      recurring_pre_tax_amount: plan.amount,
      payment_frequency_count: 1,
      payment_frequency_interval: "Month",
      subscription_period_count: 1,
      subscription_period_interval: "Month",
      created_at: at.toISOString(),
      metadata: { user_id: account.userId },
      ...data,
    },
  });
}

/** Delivers signed Dodo webhooks and removes their idempotency records afterwards. */
export interface DodoWebhooks {
  deliver(payload: string, at?: Date): Promise<WebhookDelivery>;
}

/** Drop the idempotency records this test's deliveries left behind. */
export function deleteProcessedWebhooks(webhookIds: readonly string[]): void {
  if (webhookIds.length === 0) return;
  mongosh(
    `db.processed_webhooks.deleteMany({webhook_id: {$in: ${JSON.stringify([...webhookIds])}}}); print("ok")`,
  );
}

function deletePaymentRows(userId: string): void {
  const id = JSON.stringify(userId);
  mongosh(
    `db.checkout_sessions.deleteMany({user_id: ${id}}); db.subscriptions.deleteMany({user_id: ${id}}); print("ok")`,
  );
}

/** A dev user at stage without Pro, signed in, whose payment rows are removed in teardown. */
function accountWithoutPro(
  stage: Exclude<AccountStage, "pro">,
): (
  view: { app: { baseUrl: string }; browser: Browser; request: APIRequest },
  use: (account: Account) => Promise<void>,
) => Promise<void> {
  return async ({ app, browser, request }, use) => {
    const account = await signInFreshAccount(
      { app, browser, request },
      { stage },
    );
    try {
      await use(account);
    } finally {
      deletePaymentRows(account.userId);
      await removeAccount({ browser, request }, account);
    }
  };
}

/**
 * A checkout test must not inherit a Pro grant: freshAccount has only signed
 * up (the onboarding wizard is still ahead), onboardedAccount is on the free plan.
 */
export const test = base.extend<{
  freshAccount: Account;
  onboardedAccount: Account;
  dodo: DodoWebhooks;
}>({
  freshAccount: accountWithoutPro("signed-up"),
  onboardedAccount: accountWithoutPro("onboarded"),
  dodo: async ({ request }, use) => {
    const delivered: string[] = [];
    try {
      await use({
        deliver: async (payload, at = new Date()) => {
          const webhookId = `e2e-${randomUUID()}`;
          delivered.push(webhookId);
          const delivery = await postDodoWebhook(
            request,
            payload,
            webhookId,
            Math.floor(at.getTime() / 1000),
          );
          expect(delivery.httpStatus, JSON.stringify(delivery.ack)).toBe(200);
          return delivery;
        },
      });
    } finally {
      deleteProcessedWebhooks(delivered);
    }
  },
});
