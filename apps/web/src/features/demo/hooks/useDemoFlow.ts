"use client";

import type { HeardFrom } from "@shared/api/generated";
import { useCallback, useMemo, useState } from "react";
import {
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  type OnboardingNeed,
} from "@/features/onboarding/constants";
import type { ProfessionValue } from "@/features/onboarding/constants/options.types";
import type { PlatformPreviewPlatform } from "@/features/onboarding/constants/platformPreviewMessages";
import { saveDemoAnswers } from "@/features/onboarding/state/demoHandoff";
import { track } from "@/lib/analytics";
import { buildDay, type DemoDay } from "../utils/buildDay";

export type DemoQuestion = "role" | "needs" | "platform";
type DemoStep = DemoQuestion | "day";

/** The chat app the platform question starts on. */
const DEFAULT_PLATFORM: PlatformPreviewPlatform = "imessage";

/** What an outreach link can fill in ahead: `?role=`, `?platform=`, `?from=`. */
export interface DemoPresets {
  role: ProfessionValue | null;
  platform: PlatformPreviewPlatform | null;
  heardFrom: HeardFrom | null;
}

interface DemoFlow {
  step: DemoStep;
  profession: ProfessionValue | null;
  needs: OnboardingNeed[];
  platform: PlatformPreviewPlatform;
  day: DemoDay;
  pickRole: (role: ProfessionValue) => void;
  toggleNeed: (need: OnboardingNeed) => void;
  confirmNeeds: () => void;
  pickPlatform: (platform: PlatformPreviewPlatform) => void;
  showDay: () => void;
  goTo: (step: DemoQuestion) => void;
  checkoutClicked: () => void;
}

export function useDemoFlow(presets: DemoPresets): DemoFlow {
  const [step, setStep] = useState<DemoStep>(presets.role ? "needs" : "role");
  const [profession, setProfession] = useState(presets.role);
  const [needs, setNeeds] = useState<OnboardingNeed[]>([]);
  const [platform, setPlatform] = useState(
    presets.platform ?? DEFAULT_PLATFORM,
  );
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

  const confirmNeeds = useCallback(() => {
    if (!profession || needs.length === 0) return;
    setStep("platform");
    track("demo:step_completed", {
      step: "needs",
      role: profession,
      needs_count: needs.length,
    });
  }, [profession, needs]);

  const showDay = useCallback(() => {
    if (!profession || needs.length === 0) return;
    setStep("day");
    saveDemoAnswers({
      profession,
      needs,
      platform,
      heardFrom: presets.heardFrom,
    });
    track("demo:step_completed", {
      step: "platform",
      role: profession,
      needs_count: needs.length,
      platform,
    });
  }, [profession, needs, platform, presets.heardFrom]);

  const checkoutClicked = useCallback(() => {
    if (!profession) return;
    track("demo:checkout_clicked", {
      role: profession,
      needs_count: needs.length,
      platform,
      weekly_minutes_saved: day.weeklyMinutes,
    });
  }, [profession, needs, platform, day.weeklyMinutes]);

  return {
    step,
    profession,
    needs,
    platform,
    day,
    pickRole,
    toggleNeed,
    confirmNeeds,
    pickPlatform: setPlatform,
    showDay,
    goTo: setStep,
    checkoutClicked,
  };
}
