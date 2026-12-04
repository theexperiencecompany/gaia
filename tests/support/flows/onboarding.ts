import type { Screen } from "@e2e-dev/core";

const WIZARD_ANSWERS = [
  "Engineering",
  "Inbox out of control",
  "Friend or colleague",
] as const;

/** Answer the three onboarding questions and continue after each one. */
export async function completeOnboardingWizard(screen: Screen): Promise<void> {
  for (const answer of WIZARD_ANSWERS) {
    const button = screen.getByRole("button", answer);
    await button.waitFor({ timeout: 30_000 });
    await button.tap();
    await screen.getByRole("button", "Continue").tap();
  }
}
