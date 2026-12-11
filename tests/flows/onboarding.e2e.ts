import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";
import { completeOnboardingWizard } from "../support/flows/onboarding";
import { test } from "../support/flows/payments";

interface MeOnboarding {
  onboarding?: {
    preferences?: {
      profession?: string;
      needs?: string[];
      heard_from?: string;
    };
  };
}

test.describe("onboarding", () => {
  test("saves the answers a fresh account gives", async ({
    agent,
    app,
    freshAccount,
    request,
    screen,
  }) => {
    await app.open("/onboarding");

    await completeOnboardingWizard(agent);

    // The plan step follows the questions: reaching it confirms the wizard ran.
    await screen.getByRole("tab", "Monthly").waitFor({ timeout: 60_000 });
    const me = await request.get(apiUrl("/api/v1/user/me"), {
      headers: { cookie: `dev_bypass_user=${freshAccount.email}` },
    });
    expect(
      (await me.json<MeOnboarding>()).onboarding?.preferences,
    ).toMatchObject({
      profession: "engineering",
      needs: ["inbox"],
      heard_from: "friend",
    });
  });
});
