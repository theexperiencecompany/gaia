"use client";

import { ChatDemo } from "@/features/landing/components/iphone/ChatDemo";
import { IPhoneMockup } from "@/features/landing/components/iphone/IPhoneMockup";
import type { PlatformPreviewPlatform } from "@/features/onboarding/constants/platformPreviewMessages";
import type { DayPlayback } from "../hooks/useDayPlayback";
import { clockLabel, type DemoDay } from "../utils/buildDay";

interface DemoPhoneProps {
  platform: PlatformPreviewPlatform;
  day: DemoDay;
  playback: DayPlayback;
}

/** iMessage draws on white; WhatsApp and Telegram on their light grey, as on the landing showcase. */
const SCREEN_BACKGROUND: Record<PlatformPreviewPlatform, string> = {
  imessage: "#FFFFFF",
  whatsapp: "#F6F6F6",
  telegram: "#F6F6F6",
};

/** The day replayed in the chat app they picked, on an iPhone whose clock follows the replay. */
export function DemoPhone({ platform, day, playback }: DemoPhoneProps) {
  const now = day.moments[Math.max(playback.activeIndex, 0)];
  return (
    <IPhoneMockup
      time={clockLabel(now.time).replace(/ (AM|PM)$/, "")}
      screenBackground={SCREEN_BACKGROUND[platform]}
      className="-my-16 shrink-0 scale-[0.84]"
    >
      <div className="flex h-full flex-col">
        <ChatDemo
          key={`${platform}-${playback.runId}`}
          platform={platform}
          messages={day.messages}
          title="GAIA"
          subtitle={platform === "telegram" ? "bot" : undefined}
          showComposer
          play
          onRevealed={playback.onRevealed}
        />
      </div>
    </IPhoneMockup>
  );
}
