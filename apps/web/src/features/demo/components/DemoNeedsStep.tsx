"use client";

import { OnboardingCTAButton } from "@/features/onboarding/components/OnboardingCTAButton";
import { OptionChips } from "@/features/onboarding/components/OptionChips";
import {
  isKnownNeed,
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  type OnboardingNeed,
} from "@/features/onboarding/constants";
import { DemoStepShell } from "./DemoStepShell";

interface DemoNeedsStepProps {
  profession: string | null;
  needs: OnboardingNeed[];
  onToggle: (need: OnboardingNeed) => void;
  onContinue: () => void;
  onBack: () => void;
}

export function DemoNeedsStep({
  profession,
  needs,
  onToggle,
  onContinue,
  onBack,
}: DemoNeedsStepProps) {
  const atCap = needs.length >= NEEDS_MAX_SELECTION;
  return (
    <DemoStepShell
      number={2}
      title="What do you want off your plate?"
      hint={`Pick up to ${NEEDS_MAX_SELECTION}.`}
      onBack={onBack}
    >
      <div className="max-w-2xl">
        <OptionChips
          align="center"
          label="What you want off your plate"
          options={needOptionsFor(profession)}
          isSelected={(value) => needs.some((need) => need === value)}
          isDisabled={() => atCap}
          onSelect={(value) => {
            if (isKnownNeed(value)) onToggle(value);
          }}
        />
      </div>
      <OnboardingCTAButton onClick={onContinue} disabled={needs.length === 0}>
        Show my day
      </OnboardingCTAButton>
    </DemoStepShell>
  );
}
