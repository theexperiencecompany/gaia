import type { Agent } from "@e2e-dev/core/agent";

/** The answers every onboarding flow gives, as the wizard labels them. */
export const WIZARD_ANSWERS = {
  profession: "Engineering",
  need: "Inbox out of control",
  source: "Friend or colleague",
} as const;

/** Answer the three onboarding questions, continuing after each one. */
export async function completeOnboardingWizard(agent: Agent): Promise<void> {
  await agent.act(
    "Answer the onboarding questions: pick {profession} as the profession, {need} as what you need help with, and {source} as how you heard about GAIA. Press Continue after each answer.",
    { params: WIZARD_ANSWERS },
  );
}
