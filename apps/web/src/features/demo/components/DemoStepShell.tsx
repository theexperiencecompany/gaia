"use client";

import { ArrowLeft01Icon } from "@icons";
import * as m from "motion/react-m";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MOTION_FADE_UP } from "@/features/onboarding/constants/motion";

const DEMO_STEP_COUNT = 2;

interface DemoStepShellProps {
  number: number;
  title: string;
  hint?: string;
  onBack?: () => void;
  children: ReactNode;
}

/** One question of the demo: where it sits in the three, the ask, the answers. */
export function DemoStepShell({
  number,
  title,
  hint,
  onBack,
  children,
}: DemoStepShellProps) {
  return (
    <m.section
      className="flex w-full flex-col items-center gap-6 text-center"
      {...MOTION_FADE_UP}
    >
      <div className="flex flex-col items-center gap-2">
        <div className="flex h-8 items-center gap-2 text-sm text-zinc-500">
          {onBack && (
            <GaiaButton
              variant="ghost"
              size="sm"
              isIconOnly
              aria-label="Back"
              onPress={onBack}
            >
              <ArrowLeft01Icon className="size-4" />
            </GaiaButton>
          )}
          <span>
            Step {number} of {DEMO_STEP_COUNT}
          </span>
        </div>
        <h2 className="text-2xl font-medium text-zinc-100 sm:text-3xl">
          {title}
        </h2>
        {hint && <p className="text-sm text-zinc-400">{hint}</p>}
      </div>
      {children}
    </m.section>
  );
}
