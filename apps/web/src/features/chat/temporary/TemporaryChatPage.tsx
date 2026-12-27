"use client";

import type { TemporaryChat } from "@shared/api/generated";
import type { Opening } from "@shared/mascot/moments";
import type { ReactNode, RefObject } from "react";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { useNewChatGaia } from "@/features/chat/gaia/useNewChatOpening";
import { MemorySwitch } from "./MemorySwitch";

interface TemporaryChatPageProps {
  kind: TemporaryChat;
  opening: Opening;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  composer: ReactNode;
}

/** A temporary chat with nothing in it yet: what happens to it, and whether it may use memories. */
export function TemporaryChatPage({
  kind,
  opening,
  inputRef,
  composer,
}: Readonly<TemporaryChatPageProps>) {
  const { act } = useNewChatGaia(opening, inputRef);
  return (
    <div className="flex min-h-full flex-col items-center justify-center px-4 py-8">
      <GaiaSlot name="hero" act={act} />
      <h1 className="pt-6 text-center font-serif text-4xl leading-display font-semibold tracking-tight text-balance text-ink-strong">
        Temporary chat
      </h1>
      <p className="max-w-md pt-2 text-center text-base text-pretty text-ink-muted">
        I won't remember this one. I delete it when you end it, open another
        chat, or leave it for an hour. Anything I do in your apps is still real.
      </p>
      {/* Clear of the tab that stands up behind the message box. */}
      <div className="w-full pt-16">{composer}</div>
      <div className="w-full max-w-md pt-4">
        <MemorySwitch isOn={kind === "with_memory"} />
      </div>
    </div>
  );
}
