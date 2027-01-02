"use client";

import type { Opening } from "@shared/mascot/moments";
import type { RefObject } from "react";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { useNewChatGaia } from "@/features/chat/gaia/useNewChatOpening";

interface TemporaryChatGreetingProps {
  opening: Opening;
  inputRef: RefObject<HTMLTextAreaElement | null>;
}

/** What is above the message box of a temporary chat with nothing in it yet: what happens to it. */
export function TemporaryChatGreeting({
  opening,
  inputRef,
}: Readonly<TemporaryChatGreetingProps>) {
  const { act } = useNewChatGaia(opening, inputRef);
  return (
    <>
      <GaiaSlot name="hero" act={act} />
      <h1 className="pt-8 text-center font-serif text-4xl leading-display font-semibold tracking-tight text-balance text-ink-strong">
        Temporary chat
      </h1>
      <p className="max-w-md pt-2 text-center text-base text-pretty text-ink-muted">
        I won't remember it, and it's gone when you end it.
      </p>
    </>
  );
}
