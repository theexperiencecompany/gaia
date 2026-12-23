"use client";

import { AnimatePresence } from "motion/react";
import { type DemoPresets, useDemoFlow } from "../hooks/useDemoFlow";
import { DemoDayView } from "./DemoDayView";
import { DemoNeedsStep } from "./DemoNeedsStep";
import { DemoPlatformStep } from "./DemoPlatformStep";
import { DemoRoleStep } from "./DemoRoleStep";

interface DemoPageProps {
  presets: DemoPresets;
}

export function DemoPage({ presets }: DemoPageProps) {
  const flow = useDemoFlow(presets);
  const { step, profession } = flow;

  return (
    <main className="flex min-h-dvh w-full items-center justify-center px-4 pt-28 pb-16">
      <AnimatePresence mode="wait">
        {step === "role" && (
          <DemoRoleStep
            key="role"
            profession={profession}
            onPick={flow.pickRole}
          />
        )}
        {step === "needs" && (
          <DemoNeedsStep
            key="needs"
            profession={profession}
            needs={flow.needs}
            onToggle={flow.toggleNeed}
            onContinue={flow.confirmNeeds}
            onBack={() => flow.goTo("role")}
          />
        )}
        {step === "platform" && (
          <DemoPlatformStep
            key="platform"
            platform={flow.platform}
            onPick={flow.pickPlatform}
            onContinue={flow.showDay}
            onBack={() => flow.goTo("needs")}
          />
        )}
        {step === "day" && profession && (
          <DemoDayView
            key="day"
            profession={profession}
            platform={flow.platform}
            day={flow.day}
            onEdit={() => flow.goTo("needs")}
            onCheckout={flow.checkoutClicked}
          />
        )}
      </AnimatePresence>
    </main>
  );
}
