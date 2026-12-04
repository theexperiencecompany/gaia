import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";
import { completeOnboardingWizard } from "../support/flows/onboarding";
import { test } from "../support/flows/payments";

test.describe("onboarding", () => {
  test("saves the answers a fresh account gives", async ({
    app,
    freshAccount,
    request,
    screen,
  }) => {
    await app.open("/onboarding");

    await completeOnboardingWizard(screen);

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
  });
});
