"use client";

import { ChatDemo } from "@/features/landing/components/iphone/ChatDemo";
import { IPhoneMockup } from "@/features/landing/components/iphone/IPhoneMockup";
import type { DayPlayback } from "../hooks/useDayPlayback";
import { clockLabel, type DemoDay } from "../utils/buildDay";

interface DemoPhoneProps {
  day: DemoDay;
  playback: DayPlayback;
}

/** The day replayed as an iMessage thread with GAIA on an iPhone. */
export function DemoPhone({ day, playback }: DemoPhoneProps) {
  // The status bar clock follows the moment on screen.
  const now = day.moments[Math.max(playback.activeIndex, 0)];
  return (
    <IPhoneMockup
      time={clockLabel(now.time).replace(/ (AM|PM)$/, "")}
      screenBackground="#FFFFFF"
      className="-mb-24 shrink-0 origin-top scale-[0.85] lg:scale-90"
    >
      <div className="flex h-full flex-col">
        <ChatDemo
          key={playback.runId}
          platform="imessage"
          messages={day.messages}
          title="GAIA"
          showComposer={false}
          play
          onRevealed={playback.onRevealed}
        />
      </div>
    </IPhoneMockup>
  );
}
