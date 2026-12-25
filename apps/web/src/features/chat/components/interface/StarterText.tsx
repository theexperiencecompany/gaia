import type { Opening } from "@shared/mascot/moments";
import type { RefObject } from "react";
import { GaiaSlot } from "@/features/chat/gaia/GaiaSlot";
import { useGreetingAct } from "@/features/chat/gaia/useNewChatOpening";

interface StarterTextProps {
  opening: Opening;
  /** The message box, which GAIA looks at while someone writes. */
  inputRef: RefObject<HTMLTextAreaElement | null>;
}

/** GAIA in the middle of your day, and what it says about it. */
export default function StarterText({
  opening,
  inputRef,
}: Readonly<StarterTextProps>) {
  const act = useGreetingAct(opening, inputRef);
  return (
    <div className="flex flex-col items-center text-center">
      <GaiaSlot name="hero" act={act} />
      <h1 className="mt-8 text-4xl font-medium">{opening.greeting}</h1>
      {opening.line && (
        <p className="mt-2 text-base text-ink-muted">{opening.line}</p>
      )}
    </div>
  );
}
