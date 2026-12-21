"use client";

import { AnimatePresence } from "motion/react";
import { type DemoPresets, useDemoFlow } from "../hooks/useDemoFlow";
import { DemoDayView } from "./DemoDayView";
import { DemoNeedsStep } from "./DemoNeedsStep";
import { DemoRoleStep } from "./DemoRoleStep";

interface DemoPageProps {
  presets: DemoPresets;
}

export function DemoPage({ presets }: DemoPageProps) {
  const flow = useDemoFlow(presets);
  const { step, profession } = flow;

  return (
    <main className="flex min-h-screen w-full flex-col items-center gap-12 px-4 pt-32 pb-24">
      {step !== "day" && (
        <header className="flex max-w-2xl flex-col items-center gap-3 text-center">
          <h1 className="font-serif text-4xl text-zinc-50 sm:text-5xl">
            See your day with GAIA
          </h1>
          <p className="text-zinc-400">
            Two taps, no sign-up. Then watch GAIA run a day built for you.
          </p>
        </header>
      )}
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
            onContinue={flow.showDay}
            onBack={() => flow.goTo("role")}
          />
        )}
        {step === "day" && profession && (
          <DemoDayView
            key="day"
            profession={profession}
            day={flow.day}
            onEdit={() => flow.goTo("needs")}
            onSignup={flow.signupClicked}
          />
        )}
      </AnimatePresence>
    </main>
  );
}
