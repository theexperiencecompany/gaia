import { createHmac } from "node:crypto";
import type { Browser } from "@e2e-dev/web";
import { test as base } from "@e2e-dev/web";
import type {
  CreateSubscriptionResponse,
  DodoWebhookAckResponse,
  PlanResponse,
  SubscriptionDocument,
  UserSubscriptionStatus,
} from "@gaia/shared/api/generated";
import { type APIRequest, expect } from "e2e";
import { mongosh } from "../mongo";
import { apiUrl } from "./api";

/**
 * The payments stack the e2e suite drives: the real Dodo test checkout (no
 * payment is completed), a fresh dev user per test, and the Mongo rows the API
 * writes. The plan catalogue is seeded from the Dodo test products by
 * `apps/api/scripts/payment_setup.py`.
 */

export type Plan = PlanResponse;

export type CheckoutSession = CreateSubscriptionResponse;

export type SubscriptionStatus = UserSubscriptionStatus;

export interface FreshAccount {
  email: string;
  userId: string;
}

export interface CheckoutSessionRow {
  session_id: string;
  user_id: string;
  product_id: string | null;
  created_at: string;
}

export type SubscriptionRow = Pick<
  SubscriptionDocument,
  "dodo_subscription_id" | "user_id" | "status" | "product_id"
>;

export type WebhookAck = DodoWebhookAckResponse;

export interface WebhookDelivery {
  httpStatus: number;
  ack: WebhookAck;
}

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
  freshAccount: FreshAccount,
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

/**
 * Mint a fresh dev user, sign the browser in as it, and remove its rows in
 * teardown. A fresh user keeps a checkout test from inheriting the shared dev
 * user's Pro grant, and leaves nothing behind for the next test.
 */
export const test = base.extend<{ freshAccount: FreshAccount }>({
  freshAccount: async ({ app, browser, request }, use) => {
    const email = `e2e-payments-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.test`;
    const created = await request.post(apiUrl("/api/v1/dev/users"), {
      json: { email, name: "E2E Payments" },
    });
    if (created.status < 200 || created.status >= 300) {
      throw failure(
        "mint a dev user",
        `${created.status} ${await created.text()}`,
      );
    }
    const user = await created.json<{ id: string }>();

    await browser.setCookies([
      { name: "dev_bypass_user", value: email, url: app.baseUrl },
      // What a real sign-in leaves behind: the marketing pages ask /user/me
      // only when this hint is present, and only then does the card sign in.
      { name: "gaia_signed_in", value: "1", url: app.baseUrl },
    ]);
    try {
      await use({ email, userId: user.id });
    } finally {
      await browser.clearCookies();
      deletePaymentRows(user.id);
      await request.delete(
        apiUrl(`/api/v1/dev/users/${encodeURIComponent(email)}`),
      );
    }
  },
});
