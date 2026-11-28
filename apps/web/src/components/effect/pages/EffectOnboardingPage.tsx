"use client";

import { OnboardingPage } from "@heygaia/effect-ui/pages/onboarding/OnboardingPage";
import { EffectRoot } from "@/components/effect/EffectRoot";

const ONBOARDING_PROPS = {};

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a client page. */
export function EffectOnboardingPage({
  apiBaseUrl,
}: {
  readonly apiBaseUrl: string;
}) {
  return (
    <EffectRoot
      component={OnboardingPage}
      props={ONBOARDING_PROPS}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
