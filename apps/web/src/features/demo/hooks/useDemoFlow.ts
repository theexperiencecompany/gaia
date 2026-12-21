"use client";

import type { HeardFrom } from "@shared/api/generated";
import { useCallback, useMemo, useState } from "react";
import {
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  type OnboardingNeed,
} from "@/features/onboarding/constants";
import type { ProfessionValue } from "@/features/onboarding/constants/options.types";
import { saveDemoAnswers } from "@/features/onboarding/state/demoHandoff";
import { track } from "@/lib/analytics";
import { buildDay, type DemoDay } from "../utils/buildDay";

type DemoStep = "role" | "needs" | "day";

/** What an outreach link can fill in ahead: `?role=` and `?from=`. */
export interface DemoPresets {
  role: ProfessionValue | null;
  heardFrom: HeardFrom | null;
}

interface DemoFlow {
  step: DemoStep;
  profession: ProfessionValue | null;
  needs: OnboardingNeed[];
  day: DemoDay;
  pickRole: (role: ProfessionValue) => void;
  toggleNeed: (need: OnboardingNeed) => void;
  showDay: () => void;
  goTo: (step: Exclude<DemoStep, "day">) => void;
  signupClicked: () => void;
}

export function useDemoFlow(presets: DemoPresets): DemoFlow {
  const [step, setStep] = useState<DemoStep>(presets.role ? "needs" : "role");
  const [profession, setProfession] = useState(presets.role);
  const [needs, setNeeds] = useState<OnboardingNeed[]>([]);
  const day = useMemo(() => buildDay(needs), [needs]);

  const pickRole = useCallback((role: ProfessionValue) => {
    setProfession(role);
    // A role pain picked under another role would not exist on the next grid.
    const allowed = needOptionsFor(role).map((option) => option.value);
    setNeeds((current) =>
      current.filter((need) => (allowed as readonly string[]).includes(need)),
    );
    setStep("needs");
    track("demo:step_completed", { step: "role", role });
  }, []);

  const toggleNeed = useCallback((need: OnboardingNeed) => {
    setNeeds((current) => {
      if (current.includes(need)) return current.filter((n) => n !== need);
      return current.length >= NEEDS_MAX_SELECTION
        ? current
        : [...current, need];
    });
  }, []);

  const showDay = useCallback(() => {
    if (!profession || needs.length === 0) return;
    setStep("day");
    saveDemoAnswers({ profession, needs, heardFrom: presets.heardFrom });
    track("demo:step_completed", {
      step: "needs",
      role: profession,
      needs_count: needs.length,
    });
  }, [profession, needs, presets.heardFrom]);

  const signupClicked = useCallback(() => {
    if (!profession) return;
    track("demo:signup_clicked", {
      role: profession,
      needs_count: needs.length,
      weekly_minutes_saved: day.weeklyMinutes,
    });
  }, [profession, needs, day.weeklyMinutes]);

  return {
    step,
    profession,
    needs,
    day,
    pickRole,
    toggleNeed,
    showDay,
    goTo: setStep,
    signupClicked,
  };
}
