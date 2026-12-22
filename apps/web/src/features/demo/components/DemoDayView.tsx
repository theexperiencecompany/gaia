"use client";

import { Chip, Tooltip } from "@heroui/react";
import { RedoIcon } from "@icons";
import * as m from "motion/react-m";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { OnboardingCTAButton } from "@/features/onboarding/components/OnboardingCTAButton";
import { ROLE_PHRASES } from "@/features/onboarding/constants";
import { MOTION_FADE_UP } from "@/features/onboarding/constants/motion";
import { OPTION_STYLE } from "@/features/onboarding/constants/optionStyle";
import type { ProfessionValue } from "@/features/onboarding/constants/options.types";
import type { PlatformPreviewPlatform } from "@/features/onboarding/constants/platformPreviewMessages";
import { useDayPlayback } from "../hooks/useDayPlayback";
import { useDemoCheckout } from "../hooks/useDemoCheckout";
import type { DemoDay } from "../utils/buildDay";
import { DemoMoments } from "./DemoMoments";
import { DemoPhone } from "./DemoPhone";
import { DemoSavings } from "./DemoSavings";

/** "Your day as a founder", "Your day in sales"; a typed-in role reads plainly. */
function dayLabel(profession: ProfessionValue): string {
  const phrase = ROLE_PHRASES[profession];
  if (!phrase) return "Your day with GAIA";
  return phrase.startsWith("in ")
    ? `Your day ${phrase}`
    : `Your day as ${phrase}`;
}

interface DemoDayViewProps {
  profession: ProfessionValue;
  platform: PlatformPreviewPlatform;
  day: DemoDay;
  onEdit: () => void;
  /** Records the click; the checkout itself is the demo's own. */
  onCheckout: () => void;
}

export function DemoDayView({
  profession,
  platform,
  day,
  onEdit,
  onCheckout,
}: DemoDayViewProps) {
  const playback = useDayPlayback(day);
  const checkout = useDemoCheckout();
  const { icon: RoleIcon, tint } = OPTION_STYLE[profession];

  return (
    <m.section
      className="grid w-full max-w-5xl items-center gap-12 lg:grid-cols-[minmax(0,1fr)_auto] lg:gap-20"
      {...MOTION_FADE_UP}
    >
      <div className="mx-auto flex w-full max-w-md flex-col gap-8">
        <div className="flex flex-col gap-4">
          {/* The same chip the role was picked with, so the answer reads back as itself. */}
          <Chip
            size="lg"
            variant="tertiary"
            className={shapeVariants({
              shape: "pill",
              className: `self-start ${tint.idle}`,
            })}
          >
            <RoleIcon className="size-4 shrink-0" />
            <Chip.Label className="font-medium">
              {dayLabel(profession)}
            </Chip.Label>
          </Chip>
          <DemoSavings
            minutesSoFar={playback.minutesSoFar}
            weeklyMinutes={day.weeklyMinutes}
          />
        </div>
        <DemoMoments moments={day.moments} activeIndex={playback.activeIndex} />
        <div className="flex flex-wrap items-center gap-2">
          <OnboardingCTAButton
            disabled={checkout.isDisabled}
            onClick={() => {
              onCheckout();
              void checkout.start();
            }}
          >
            {checkout.isSubscribed
              ? "Open GAIA"
              : `Get this day for ${checkout.dailyPrice} a day`}
          </OnboardingCTAButton>
          <Tooltip delay={150}>
            <GaiaButton
              variant="ghost"
              isIconOnly
              aria-label="Replay the day"
              onPress={playback.replay}
            >
              <RedoIcon className="size-4" />
            </GaiaButton>
            <Tooltip.Content placement="top">Replay the day</Tooltip.Content>
          </Tooltip>
          <GaiaButton variant="ghost" onPress={onEdit}>
            Change answers
          </GaiaButton>
        </div>
      </div>
      <div className="flex justify-center">
        <DemoPhone platform={platform} day={day} playback={playback} />
      </div>
    </m.section>
  );
}
