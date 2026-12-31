"use client";

import type { Opening } from "@shared/mascot/moments";
import type { RefObject } from "react";
import { ChatSuggestions } from "@/features/chat/components/interface/sections/ChatSuggestions";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { useNewChatGaia } from "@/features/chat/gaia/useNewChatOpening";
import { useIsTyping } from "@/stores/composerStore";

interface NewChatHeaderProps {
  opening: Opening;
  /** The message box, which GAIA looks at while someone writes. */
  inputRef: RefObject<HTMLTextAreaElement | null>;
}

/** Isolated hero mascot so per-keystroke gaze updates never re-render the new-chat heading or suggestions. */
function NewChatHeroGaia({ opening, inputRef }: Readonly<NewChatHeaderProps>) {
  const { act } = useNewChatGaia(opening, inputRef);
  return <GaiaSlot name="hero" act={act} />;
}

/** Fades suggestions on a boolean typing selector instead of every character typed. */
export function NewChatSuggestionsTray({
  suggestions,
}: Readonly<{ suggestions: Opening["suggestions"] }>) {
  const isWriting = useIsTyping();
  return (
    <div
      inert={isWriting || undefined}
      className={`w-full max-w-xl pt-4 transition-opacity duration-200 ${isWriting ? "opacity-0" : "opacity-100"}`}
    >
      <ChatSuggestions first={suggestions} />
    </div>
  );
}

/** What stands over a new chat's message box: GAIA in the middle of your day. */
export function NewChatHeader({
  opening,
  inputRef,
}: Readonly<NewChatHeaderProps>) {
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
