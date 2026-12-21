"use client";

import { OptionChips } from "@/features/onboarding/components/OptionChips";
import { professionOptions } from "@/features/onboarding/constants";
import type { ProfessionValue } from "@/features/onboarding/constants/options.types";
import { isProfession } from "../utils/presets";
import { DemoStepShell } from "./DemoStepShell";

interface DemoRoleStepProps {
  profession: ProfessionValue | null;
  onPick: (role: ProfessionValue) => void;
}

export function DemoRoleStep({ profession, onPick }: DemoRoleStepProps) {
  return (
    <DemoStepShell number={1} title="What do you do for work?">
      <div className="max-w-xl">
        <OptionChips
          align="center"
          label="Your role"
          options={professionOptions}
          isSelected={(value) => value === profession}
          onSelect={(value) => {
            if (isProfession(value)) onPick(value);
          }}
        />
      </div>
    </DemoStepShell>
  );
}
