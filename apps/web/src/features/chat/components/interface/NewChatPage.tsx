"use client";

import type { Opening } from "@shared/mascot/moments";
import type { ReactNode, RefObject } from "react";
import { ChatSuggestions } from "@/features/chat/components/interface/sections/ChatSuggestions";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { useNewChatGaia } from "@/features/chat/gaia/useNewChatOpening";
import { useIsTyping } from "@/stores/composerStore";

interface NewChatPageProps {
  opening: Opening;
  /** The message box, which GAIA looks at while someone writes. */
  inputRef: RefObject<HTMLTextAreaElement | null>;
  composer: ReactNode;
}

/** Isolated hero mascot so per-keystroke gaze updates never re-render the new-chat heading or suggestions. */
function NewChatHeroGaia({
  opening,
  inputRef,
}: Readonly<{
  opening: Opening;
  inputRef: RefObject<HTMLTextAreaElement | null>;
}>) {
  const { act } = useNewChatGaia(opening, inputRef);
  return <GaiaSlot name="hero" act={act} />;
}

/** Fades suggestions on a boolean typing selector instead of every character typed. */
function NewChatSuggestionsTray({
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

/** A chat with nothing in it yet: GAIA in the middle of your day, the message box, and a few things to ask for under it. */
export function NewChatPage({
  opening,
  inputRef,
  composer,
}: Readonly<NewChatPageProps>) {
  return (
    <div className="flex min-h-full flex-col items-center justify-center px-4 py-8">
      <NewChatHeroGaia opening={opening} inputRef={inputRef} />
      <h1 className="pt-6 text-center font-serif text-4xl leading-display font-semibold tracking-tight text-balance text-ink-strong">
        {opening.greeting}
      </h1>
      {opening.line && (
        <p className="pt-2 text-center text-base text-ink-muted">
          {opening.line}
        </p>
      )}
      {/* Clear of the tab that stands up behind the message box. */}
      <div className="w-full pt-16">{composer}</div>
      {/* Its room stays while it is gone, so the message box never moves. */}
      <NewChatSuggestionsTray suggestions={opening.suggestions} />
    </div>
  );
}
