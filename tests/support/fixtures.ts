import { randomUUID } from "node:crypto";
import type { Browser } from "@e2e-dev/web";
import { test as base } from "@e2e-dev/web";
import { type APIRequest, expect } from "e2e";
import { apiUrl } from "./flows/api";

/** A dev user minted for one test; `headers` sign a `request` call in as it. */
export interface Account {
  email: string;
  userId: string;
  headers: Record<string, string>;
}

/**
 * How far a minted account has got: signed up only (the onboarding wizard
 * still ahead), onboarded on the free plan, or onboarded on Pro.
 */
export type AccountStage = "signed-up" | "onboarded" | "pro";

/**
 * Mint a dev user at stage and sign the browser in as it. One account per test keeps every test's starting screen identical
 * from run to run, which is what lets the replay cache match.
 */
export async function signInFreshAccount(
  {
    app,
    browser,
    request,
  }: { app: { baseUrl: string }; browser: Browser; request: APIRequest },
  {
    stage,
    email = `e2e-${randomUUID()}@example.test`,
  }: { stage: AccountStage; email?: string },
): Promise<Account> {
  const created = await request.post(apiUrl("/api/v1/dev/users"), {
    json: { email, name: "E2E" },
  });
  if (created.status < 200 || created.status >= 300) {
    throw new Error(
      `mint a dev user: ${created.status} ${await created.text()}`,
    );
  }
  const { id } = await created.json<{ id: string }>();
  // The dev seed completes onboarding, and grants Pro when asked.
  if (stage !== "signed-up") {
    const seeded = await request.post(apiUrl("/api/v1/dev/seed"), {
      json: { email, pro: stage === "pro" },
    });
    if (seeded.status !== 200) {
      throw new Error(
        `seed a ${stage} account: ${seeded.status} ${await seeded.text()}`,
      );
    }
  }
  await browser.setCookies([
    { name: "dev_bypass_user", value: email, url: app.baseUrl },
    // What a real sign-in leaves behind: the marketing pages ask /user/me
    // only when this hint is present.
    { name: "gaia_signed_in", value: "1", url: app.baseUrl },
  ]);
  return { email, userId: id, headers: { "X-Dev-User": email } };
}

/** Sign the browser out and delete the user with every row the dev API seeded or the test made. */
export async function removeAccount(
  { browser, request }: { browser: Browser; request: APIRequest },
  account: Account,
): Promise<void> {
  await browser.clearCookies();
  const removed = await request.delete(
    apiUrl(`/api/v1/dev/users/${encodeURIComponent(account.email)}`),
  );
  expect(removed.status).toBe(200);
}

/** A to-do the test acts on, and a newer neighbor it must leave alone. */
export type FixtureTask = {
  id: string;
  title: string;
  /** The newest-first list shows the neighbor above `title`. */
  neighborId: string;
  neighborTitle: string;
};

async function createTask(
  request: APIRequest,
  account: Account,
  title: string,
): Promise<string> {
  const response = await request.post(apiUrl("/api/v1/tasks"), {
    json: { title },
    headers: account.headers,
  });
  expect(response.status).toBe(201);
  const body = await response.json<{ id?: unknown }>();
  if (typeof body.id !== "string") {
    throw new Error(`POST /tasks returned no id: ${JSON.stringify(body)}`);
  }
  return body.id;
}

export const test = base.extend<{ account: Account; task: FixtureTask }>({
  account: [
    async ({ app, browser, request }, use) => {
      const account = await signInFreshAccount(
        { app, browser, request },
        { stage: "pro" },
      );
      try {
        await use(account);
      } finally {
        await removeAccount({ browser, request }, account);
      }
    },
    { auto: true },
  ],
  task: async ({ account, request }, use) => {
    const title = "Renew the passport";
    const neighborTitle = "Book the dentist";
    const id = await createTask(request, account, title);
    // Created second, so it is the first row in this newest-first list: a
    // delete that always removes row one cannot pass the test that uses it.
    const neighborId = await createTask(request, account, neighborTitle);
    await use({ id, title, neighborId, neighborTitle });
  },
});
