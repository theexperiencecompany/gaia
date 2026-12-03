import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";

interface FreshAccount {
  email: string;
}

const withFreshAccount = test.extend<{ freshAccount: FreshAccount }>({
  freshAccount: async ({ app, browser, request }, use) => {
    const email = `e2e-onboarding-${Date.now()}@example.test`;
    const created = await request.post(apiUrl("/api/v1/dev/users"), {
      json: { email, name: "E2E Onboarding" },
    });
    if (created.status < 200 || created.status >= 300) {
      throw new Error(
        `dev user mint failed: ${created.status} ${await created.text()}`,
      );
    }

    await browser.setCookies([
      { name: "dev_bypass_user", value: email, url: app.baseUrl },
    ]);
    try {
      await use({ email });
    } finally {
      await browser.clearCookies();
      await request.delete(
        apiUrl(`/api/v1/dev/users/${encodeURIComponent(email)}`),
      );
    }
  },
});

test.describe("onboarding", () => {
  withFreshAccount(
    "saves the answers a fresh account gives",
    async ({ app, freshAccount, request, screen }) => {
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

      await expect
        .poll(
          async () => {
            const me = await request.get(apiUrl("/api/v1/user/me"), {
              headers: { cookie: `dev_bypass_user=${freshAccount.email}` },
            });
            const body = (await me.json()) as {
              onboarding?: {
                preferences?: {
                  profession?: string;
                  needs?: string[];
                  heard_from?: string;
                };
              };
            };
            return body.onboarding?.preferences;
          },
          { timeout: 30_000 },
        )
        .toMatchObject({
          profession: "engineering",
          needs: ["inbox"],
          heard_from: "friend",
        });
    },
  );
});
