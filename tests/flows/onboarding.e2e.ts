import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";
import { completeOnboardingWizard } from "../support/flows/onboarding";
import { test } from "../support/flows/payments";

interface MeOnboarding {
  mascot?: { name?: string; skin?: string };
  onboarding?: {
    preferences?: {
      profession?: string;
      needs?: string[];
      heard_from?: string;
    };
  };
}

test.describe("onboarding", () => {
  test("saves the answers and the GAIA a fresh account makes", async ({
    agent,
    app,
    freshAccount,
    request,
    screen,
  }) => {
    await app.open("/onboarding");

    await completeOnboardingWizard(agent);

    const sunshine = screen.getByRole("button", "Sunshine");
    await sunshine.waitFor({ timeout: 60_000 });
    await sunshine.tap();
    await screen.getByRole("button", "Save").tap();

    // The plans come last: reaching them confirms both steps before were saved.
    await screen.getByRole("tab", "Monthly").waitFor({ timeout: 60_000 });
    const me = await request.get(apiUrl("/api/v1/user/me"), {
      headers: { cookie: `dev_bypass_user=${freshAccount.email}` },
    });
    const { onboarding, mascot } = await me.json<MeOnboarding>();
    expect(mascot).toMatchObject({ name: "GAIA", skin: "sunshine" });
    expect(onboarding?.preferences).toMatchObject({
      profession: "engineering",
      needs: ["inbox"],
      heard_from: "friend",
    });
  });
});
