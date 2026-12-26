import type { Screen } from "@e2e-dev/core";
import type { Agent } from "@e2e-dev/core/agent";

/** The answers every onboarding flow gives, as the wizard labels them. */
const WIZARD_ANSWERS = {
  profession: "Engineering",
  need: "Inbox out of control",
  source: "Friend or colleague",
} as const;

/** Answer the three onboarding questions, continuing after each one. */
export async function completeOnboardingWizard(agent: Agent): Promise<void> {
  await agent.act(
    "Answer the onboarding questions: pick {profession} as the profession, {need} as what you need help with, and {source} as how you heard about GAIA. Press Continue after each answer. You are done as soon as the screen says Meet your GAIA: change nothing there.",
    { params: WIZARD_ANSWERS },
  );
}

/** Leave GAIA as it is: the step between the questions and the plans. */
export async function keepPlainGaia(screen: Screen): Promise<void> {
  const skip = screen.getByRole("button", "Skip for now");
  await skip.waitFor({ timeout: 60_000 });
  await skip.tap();
}
