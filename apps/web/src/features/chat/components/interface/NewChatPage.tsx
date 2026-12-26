"use client";

import type { Opening } from "@shared/mascot/moments";
import { type ReactNode, type RefObject, useState } from "react";
import { ChatSuggestions } from "@/features/chat/components/interface/sections/ChatSuggestions";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { useNewChatGaia } from "@/features/chat/gaia/useNewChatOpening";
import { FirstStepsBar } from "@/features/first-steps/components/FirstStepsBar";
import type { FirstStepStatus } from "@/types/features/firstStepsTypes";

/** What gives way while someone writes: it fades, and can no longer be reached. Its room stays. */
function GivesWay({
  isGone,
  className = "",
  children,
}: Readonly<{ isGone: boolean; className?: string; children: ReactNode }>) {
  return (
    <div
      inert={isGone || undefined}
      className={`w-full transition-opacity duration-200 ${isGone ? "opacity-0" : "opacity-100"} ${className}`}
    >
      {children}
    </div>
  );
}

interface NewChatPageProps {
  opening: Opening;
  /** The message box, which GAIA looks at while someone writes. */
  inputRef: RefObject<HTMLTextAreaElement | null>;
  /** What to do first; null once all of it is done. */
  steps: readonly FirstStepStatus[] | null;
  /** The message box, where a chat with messages has it too. */
  composer: ReactNode;
}

/** A chat with nothing in it yet, as on the phone: GAIA in the middle of your day, and a few things to ask for over the message box. */
export function NewChatPage({
  opening,
  inputRef,
  steps,
  composer,
}: Readonly<NewChatPageProps>) {
  const [wantsSteps, setWantsSteps] = useState(false);
  const isStepsOpen = wantsSteps && steps !== null;
  const { act, size, isWriting } = useNewChatGaia(
    opening,
    inputRef,
    isStepsOpen,
  );
  return (
    <div className="flex min-h-full flex-col items-center px-4">
      {steps && (
        <GivesWay isGone={isWriting} className="max-w-xl pt-4">
          <FirstStepsBar
            steps={steps}
            isOpen={isStepsOpen}
            onToggle={() => setWantsSteps(!wantsSteps)}
          />
        </GivesWay>
      )}
      <div className="flex w-full flex-1 flex-col items-center justify-center py-8 text-center">
        {/* A new place for each size, so GAIA flies into it. */}
        <GaiaSlot key={size} name="hero" size={size} act={act} />
        <GivesWay isGone={isWriting} className="pt-6">
          <h1 className="text-3xl font-medium text-ink-strong">
            {opening.greeting}
          </h1>
          {opening.line && (
            <p className="pt-1.5 text-base text-ink-muted">{opening.line}</p>
          )}
        </GivesWay>
      </div>
      {/* Clear of the tab that stands up behind the message box. */}
      <GivesWay isGone={isWriting || isStepsOpen} className="max-w-xl pb-12">
        <ChatSuggestions first={opening.suggestions} />
      </GivesWay>
      <div className="w-full pb-2">{composer}</div>
    </div>
  );
}
