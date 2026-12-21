"use client";

import { RepeatIcon } from "@icons";
import * as m from "motion/react-m";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { signupCtaHref } from "@/features/auth/utils/signupCta";
import { OnboardingCTAButton } from "@/features/onboarding/components/OnboardingCTAButton";
import { ROLE_PHRASES } from "@/features/onboarding/constants";
import { MOTION_FADE_UP } from "@/features/onboarding/constants/motion";
import { useDayPlayback } from "../hooks/useDayPlayback";
import type { DemoDay } from "../utils/buildDay";
import { DemoPhone } from "./DemoPhone";
import { DemoSavings } from "./DemoSavings";
import { DemoTimeline } from "./DemoTimeline";

interface DemoDayViewProps {
  profession: string;
  day: DemoDay;
  onEdit: () => void;
  onSignup: () => void;
}

export function DemoDayView({
  profession,
  day,
  onEdit,
  onSignup,
}: DemoDayViewProps) {
  const playback = useDayPlayback(day);
  const who = ROLE_PHRASES[profession];

  return (
    <m.section
      className="flex w-full flex-col-reverse items-center gap-10 lg:flex-row lg:items-start lg:justify-center"
      {...MOTION_FADE_UP}
    >
      <div className="flex w-full max-w-md flex-col gap-6">
        <div className="flex flex-col gap-2">
          <h2 className="text-2xl font-medium text-zinc-100 sm:text-3xl">
            {who ? `A day with GAIA when you're ${who}` : "A day with GAIA"}
          </h2>
          <p className="text-zinc-400">
            Built from what you picked. Every message here is work you never
            touch.
          </p>
        </div>
        <DemoTimeline
          moments={day.moments}
          activeIndex={playback.activeIndex}
        />
        <DemoSavings
          minutesSoFar={playback.minutesSoFar}
          weeklyMinutes={day.weeklyMinutes}
          finished={playback.finished}
        />
        <div className="flex flex-col items-start gap-3">
          <OnboardingCTAButton href={signupCtaHref()} onClick={onSignup}>
            Get this day, starting tomorrow
          </OnboardingCTAButton>
          <p className="text-sm text-zinc-500">
            Your answers come with you, so setup takes a minute.
          </p>
          <div className="flex gap-2">
            <GaiaButton variant="ghost" size="sm" onPress={playback.replay}>
              <RepeatIcon className="size-4" />
              Replay
            </GaiaButton>
            <GaiaButton variant="ghost" size="sm" onPress={onEdit}>
              Change answers
            </GaiaButton>
          </div>
        </div>
        <p className="text-xs text-zinc-600">
          Time saved is an estimate, from typical time spent on these tasks each
          week.
        </p>
      </div>
      <DemoPhone day={day} playback={playback} />
    </m.section>
  );
}
