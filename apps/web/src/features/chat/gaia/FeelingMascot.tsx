"use client";

import { AnimatePresence } from "motion/react";
import {
  type ComponentProps,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { MAIN_CONTENT_ID } from "@/components/navigation/SkipToContentLink";
import { Mascot } from "@/features/mascot/components/Mascot";
import { FEELINGS } from "./feelings";
import { ThoughtCloud } from "./ThoughtCloud";

/** Long enough that a pointer passing over it wakes nothing. */
const LINGER_MS = 500;
/** A GAIA this wide has a full-size thought; one beside words a small one. */
const LARGE_PX = 80;
/** What the widest thought takes to the left of GAIA. */
const ROOM_PX = { small: 90, large: 105 };

/** Whether a thought fits between GAIA and the sidebar. */
function hasRoom(gaia: HTMLElement, isSmall: boolean): boolean {
  const page = document.getElementById(MAIN_CONTENT_ID);
  const edge = page?.getBoundingClientRect().left ?? 0;
  const free = gaia.getBoundingClientRect().left - edge;
  return free >= (isSmall ? ROOM_PX.small : ROOM_PX.large);
}

/** A living GAIA that shares how it feels once the pointer rests on it, and keeps up as its face changes. */
export function FeelingMascot(
  props: Readonly<Omit<ComponentProps<typeof Mascot>, "onFeeling">>,
) {
  const [mood, setMood] = useState("neutral");
  const [isOpen, setIsOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const close = useCallback(() => {
    clearTimeout(timer.current);
    setIsOpen(false);
  }, []);
  const isSmall = props.size < LARGE_PX;
  const feeling = FEELINGS[mood];

  return (
    <div
      ref={ref}
      className="relative size-fit"
      onPointerEnter={({ pointerType }) => {
        if (pointerType !== "mouse") return;
        clearTimeout(timer.current);
        timer.current = setTimeout(
          () =>
            setIsOpen(ref.current !== null && hasRoom(ref.current, isSmall)),
          LINGER_MS,
        );
      }}
      onPointerLeave={close}
      onContextMenuCapture={close}
    >
      <Mascot {...props} onFeeling={setMood} />
      <AnimatePresence>
        {isOpen && feeling && (
          <ThoughtCloud key="cloud" isSmall={isSmall}>
            {feeling}
          </ThoughtCloud>
        )}
      </AnimatePresence>
    </div>
  );
}
