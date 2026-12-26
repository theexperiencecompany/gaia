import {
  completeOnboardingWizard,
  keepPlainGaia,
} from "../support/flows/onboarding";
import {
  planFor,
  readPlans,
  subscribeAndRecord,
  test,
} from "../support/flows/payments";

test.describe("onboarding completion", { tags: ["payments"] }, () => {
  test("a fresh account runs the wizard to the plan step and reaches the Dodo test checkout", async ({
    agent,
    app,
    browser,
    freshAccount,
    request,
    screen,
  }) => {
    const monthly = planFor(await readPlans(request), "monthly");

    await app.open("/onboarding");
    await completeOnboardingWizard(agent);
    await keepPlainGaia(screen);

    const subscribe = screen.getByRole("button", "Subscribe");
    await subscribe.waitFor({ timeout: 60_000 });
    await subscribeAndRecord(browser, freshAccount, monthly, () =>
      subscribe.tap(),
    );
  });
});
