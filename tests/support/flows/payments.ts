import { execFileSync } from "node:child_process";
import { createHmac } from "node:crypto";
import type { Browser } from "@e2e-dev/web";
import { test as base } from "@e2e-dev/web";
import { type APIRequest, expect } from "e2e";
import { apiUrl } from "./api";

/**
 * The payments stack the e2e suite drives: the real Dodo test checkout (no
 * payment is completed), a fresh dev user per test, and the Mongo rows the API
 * writes. The plan catalogue is seeded from the Dodo test products by
 * `apps/api/scripts/seed_dev_plans.py`.
 */

const MONGO_URI =
  process.env.E2E_MONGO_URI ??
  `mongodb://localhost:27017/${process.env.MONGO_DB_NAME ?? "GAIA"}`;

export interface Plan {
  id: string;
  name: string;
  duration: "monthly" | "yearly";
  amount: number;
  currency: string;
  dodo_product_id: string;
  plan_type: "pro" | "enterprise" | "free";
  is_active: boolean;
}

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

export interface SubscriptionRow {
  dodo_subscription_id: string;
  user_id: string;
  status: string;
  product_id: string | null;
}

export interface WebhookAck {
  status: "success";
  event_type: string;
  processing_status: string;
  message: string;
}

export interface WebhookDelivery {
  httpStatus: number;
  ack: WebhookAck;
}

function mongosh(script: string): string {
  return execFileSync("mongosh", [MONGO_URI, "--quiet", "--eval", script], {
    encoding: "utf8",
  }).trim();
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
    "the plan catalogue is empty: seed it from the Dodo test products with `bash scripts/dev/infisical-run.sh bash -c 'cd apps/api && uv run --frozen --no-sync python scripts/seed_dev_plans.py'`",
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
      "run scripts/seed_dev_plans.py against this stack",
    );
  }
  return plan;
}

/**
 * The checkout the API opened on Dodo test mode: the overlay's iframe points
 * at the overlay form of that session, on Dodo's test checkout host.
 */
export async function expectDodoCheckout(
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

export function checkoutSessionsFor(userId: string): CheckoutSessionRow[] {
  const script = `JSON.stringify(db.checkout_sessions.find({user_id: ${JSON.stringify(userId)}}).toArray())`;
  return JSON.parse(mongosh(script)) as CheckoutSessionRow[];
}

export function subscriptionsFor(userId: string): SubscriptionRow[] {
  const script = `JSON.stringify(db.subscriptions.find({user_id: ${JSON.stringify(userId)}}, {dodo_subscription_id: 1, user_id: 1, status: 1, product_id: 1}).toArray())`;
  return JSON.parse(mongosh(script)) as SubscriptionRow[];
}

/** The secret `payment_webhook_service` verifies with; the API reads the same Infisical secret. */
export function paymentWebhookSecret(): string {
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
export function signWebhook(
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
