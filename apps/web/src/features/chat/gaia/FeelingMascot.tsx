"use client";

import { AnimatePresence } from "motion/react";
import {
  type ComponentProps,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { Mascot } from "@/features/mascot/components/Mascot";
import { FEELINGS } from "./feelings";
import { ThoughtCloud } from "./ThoughtCloud";

/** Long enough that a pointer passing over it wakes nothing. */
const LINGER_MS = 500;

/** A living GAIA that shares how it feels once the pointer rests on it, and keeps up as its face changes. */
export function FeelingMascot(
  props: Readonly<Omit<ComponentProps<typeof Mascot>, "onFeeling">>,
) {
  const [mood, setMood] = useState("neutral");
  const [isOpen, setIsOpen] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const close = useCallback(() => {
    clearTimeout(timer.current);
    setIsOpen(false);
  }, []);
  const feeling = FEELINGS[mood];

  return (
    <div
      className="relative size-fit"
      onPointerEnter={({ pointerType }) => {
        if (pointerType !== "mouse") return;
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setIsOpen(true), LINGER_MS);
      }}
      onPointerLeave={close}
      onContextMenuCapture={close}
    >
      <Mascot {...props} onFeeling={setMood} />
      <AnimatePresence>
        {isOpen && feeling && (
          <ThoughtCloud key="cloud">{feeling}</ThoughtCloud>
        )}
      </AnimatePresence>
    </div>
  );
}
