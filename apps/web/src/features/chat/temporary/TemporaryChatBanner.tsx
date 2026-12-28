"use client";

import type { MascotActivity } from "@shared/mascot/activity";
import { ChatBanner } from "@/features/chat/components/banners/ChatBanner";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";

const ON_THE_LOOKOUT: MascotActivity = { state: "idle", mood: "suspicious" };

/** Over the temporary chat on screen: GAIA undercover, and what becomes of what is said. */
export function TemporaryChatBanner() {
  const kind = useTemporaryChatStore((state) => state.chat?.kind);
  if (!kind) return null;
  return (
    <ChatBanner activity={ON_THE_LOOKOUT} title="Off the record">
      {kind === "with_memory"
        ? "I know you, but I won't remember this."
        : "I won't remember any of this."}{" "}
      End it and it's{" "}
      <span className="inline-block font-medium text-ink blur-xs transition-[filter] duration-200 hover:blur-none">
        gone
      </span>
      .
    </ChatBanner>
  );
}
