"use client";

import { Tick02Icon } from "@icons";
import Image from "next/image";
import { OnboardingCTAButton } from "@/features/onboarding/components/OnboardingCTAButton";
import {
  PLATFORM_ICONS,
  PLATFORM_LABELS,
  PLATFORM_PREVIEW_ORDER,
  type PlatformPreviewPlatform,
} from "@/features/onboarding/constants/platformPreviewMessages";
import { cn } from "@/lib/utils";
import { DemoQuestion } from "./DemoQuestion";

interface DemoPlatformStepProps {
  platform: PlatformPreviewPlatform;
  onPick: (platform: PlatformPreviewPlatform) => void;
  onContinue: () => void;
  onBack: () => void;
}

/** iMessage first: it is the default pick. */
const ORDER: PlatformPreviewPlatform[] = [
  "imessage",
  ...PLATFORM_PREVIEW_ORDER.filter((p) => p !== "imessage"),
];

export function DemoPlatformStep({
  platform,
  onPick,
  onContinue,
  onBack,
}: DemoPlatformStepProps) {
  return (
    <DemoQuestion
      number={3}
      title="Which chat app do you use the most?"
      hint="No new app to learn. GAIA texts you where you already are."
      onBack={onBack}
      action={
        <OnboardingCTAButton onClick={onContinue}>
          Show my day
        </OnboardingCTAButton>
      }
    >
      <fieldset
        aria-label="Chat app"
        className="flex min-w-0 flex-wrap justify-center gap-3"
      >
        {ORDER.map((option) => {
          const selected = option === platform;
          return (
            <button
              key={option}
              type="button"
              aria-pressed={selected}
              onClick={() => onPick(option)}
              className={cn(
                "relative flex w-36 cursor-pointer flex-col items-center gap-3 rounded-2xl p-5 transition-all duration-200 active:scale-[0.97]",
                selected
                  ? "bg-zinc-800 ring-2 ring-accent"
                  : "bg-zinc-900 hover:bg-zinc-800",
              )}
            >
              {selected && (
                <span className="absolute top-2.5 right-2.5 flex size-5 items-center justify-center rounded-full bg-accent text-accent-foreground">
                  <Tick02Icon className="size-3" />
                </span>
              )}
              <Image
                src={PLATFORM_ICONS[option]}
                alt=""
                width={52}
                height={52}
                aria-hidden
              />
              <span className="font-medium text-zinc-100">
                {PLATFORM_LABELS[option]}
              </span>
            </button>
          );
        })}
      </fieldset>
    </DemoQuestion>
  );
}
