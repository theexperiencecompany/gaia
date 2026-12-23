"use client";

import { OptionChips } from "@/features/onboarding/components/OptionChips";
import { professionOptions } from "@/features/onboarding/constants";
import type { ProfessionValue } from "@/features/onboarding/constants/options.types";
import { isProfession } from "../utils/presets";
import { DemoQuestion } from "./DemoQuestion";

interface DemoRoleStepProps {
  profession: ProfessionValue | null;
  onPick: (role: ProfessionValue) => void;
}

export function DemoRoleStep({ profession, onPick }: DemoRoleStepProps) {
  return (
    <DemoQuestion
      number={1}
      title="What do you do for work?"
      hint="Three taps, no sign-up. Then watch a day GAIA runs for you."
    >
      <OptionChips
        align="center"
        label="Your role"
        options={professionOptions}
        isSelected={(value) => value === profession}
        onSelect={(value) => {
          if (isProfession(value)) onPick(value);
        }}
      />
    </DemoQuestion>
  );
}
