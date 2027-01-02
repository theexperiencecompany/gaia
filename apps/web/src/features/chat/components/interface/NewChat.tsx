"use client";

import type { Opening } from "@shared/mascot/moments";
import type { RefObject } from "react";
import { ChatSuggestions } from "@/features/chat/components/interface/sections/ChatSuggestions";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { useNewChatGaia } from "@/features/chat/gaia/useNewChatOpening";
import { useIsTyping } from "@/stores/composerStore";

interface NewChatGreetingProps {
  opening: Opening;
  /** The message box, which GAIA looks at while someone writes. */
  inputRef: RefObject<HTMLTextAreaElement | null>;
}

/** Isolated hero mascot so per-keystroke gaze updates never re-render the new-chat heading or suggestions. */
function NewChatHeroGaia({
  opening,
  inputRef,
}: Readonly<NewChatGreetingProps>) {
  const { act } = useNewChatGaia(opening, inputRef);
  return <GaiaSlot name="hero" act={act} />;
}

/** What is under the message box of a new chat: a few things to ask for, until someone writes their own. */
export function NewChatSuggestions({
  suggestions,
}: Readonly<{ suggestions: Opening["suggestions"] }>) {
  // A boolean, so a typed letter never renders this again.
  const isWriting = useIsTyping();
  // Its room stays while it is gone, so the message box never moves.
  return (
    <div
      inert={isWriting || undefined}
      className={`w-full max-w-xl transition-opacity duration-200 ${isWriting ? "opacity-0" : "opacity-100"}`}
    >
      <ChatSuggestions first={suggestions} />
    </div>
  );
}

/** What is above the message box of a chat with nothing in it yet: GAIA in the middle of your day. */
export function NewChatGreeting({
  opening,
  inputRef,
}: Readonly<NewChatGreetingProps>) {
  return (
    <>
      <NewChatHeroGaia opening={opening} inputRef={inputRef} />
      <h1 className="pt-6 text-center font-serif text-4xl leading-display font-semibold tracking-tight text-balance text-ink-strong">
        {opening.greeting}
      </h1>
      {opening.line && (
        <p className="pt-2 text-center text-base text-ink-muted">
          {opening.line}
        </p>
      )}
    </>
  );
}
