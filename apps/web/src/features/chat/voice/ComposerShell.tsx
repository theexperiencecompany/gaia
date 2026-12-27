"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { AnimatePresence, useReducedMotion, useSpring } from "motion/react";
import * as m from "motion/react-m";
import {
  type ReactNode,
  type RefObject,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { CallBox } from "@/features/chat/voice/CallBox";
import { CallLight } from "@/features/chat/voice/CallLight";
import { cn } from "@/lib/utils";
import { useCall, useVoiceModeActive } from "@/stores/voiceModeStore";

/** Settles in about half a second, and never past where it is going: the words stand on it. */
const SHAPE = { stiffness: 190, damping: 28 };
const HIDDEN = { opacity: 0 };
const SHOWN = { opacity: 1 };
const CHANGE = { duration: 0.24 };

interface ComposerShellProps {
  boxRef: RefObject<HTMLDivElement | null>;
  onEndCall: () => void;
  /** Everything there is to type with. It stays where it is during a call, only out of sight, so a draft is never lost. */
  children: ReactNode;
}

/** The message box itself: around what you type, or, in a call, around what you say. */
export function ComposerShell({
  boxRef,
  onEndCall,
  children,
}: Readonly<ComposerShellProps>) {
  const isInCall = useVoiceModeActive();
  const { phase } = useCall();
  const isCalm = useReducedMotion() ?? false;
  const typingRef = useRef<HTMLDivElement>(null);
  const callRef = useRef<HTMLDivElement>(null);
  const height = useSpring(0, SHAPE);
  // Its height is its own only for a call, and until it is back around what you type.
  const [isShaped, setIsShaped] = useState(isInCall);
  if (isInCall && !isShaped) setIsShaped(true);

  const wasInCall = useRef(false);
  useLayoutEffect(() => {
    const typing = typingRef.current;
    const call = callRef.current;
    if (!typing) return;
    if (isInCall && call) {
      const isOpening = !wasInCall.current;
      wasInCall.current = true;
      if (isOpening) height.jump(typing.offsetHeight);
      const reshape = () =>
        isCalm ? height.jump(call.offsetHeight) : height.set(call.offsetHeight);
      reshape();
      const observer = new ResizeObserver(reshape);
      observer.observe(call);
      return () => observer.disconnect();
    }
    if (!wasInCall.current) return;
    wasInCall.current = false;
    const finish = () => setIsShaped(false);
    if (isCalm || height.get() === typing.offsetHeight) {
      finish();
      return;
    }
    height.set(typing.offsetHeight);
    const stop = height.on("animationComplete", finish);
    return () => stop();
  }, [isInCall, height, isCalm]);

  return (
    <m.div
      ref={boxRef}
      data-call={isInCall ? phase : undefined}
      className={surfaceVariants({
        tone: "input",
        size: "lg",
        pad: "none",
        className: "searchbar relative z-2",
      })}
      style={{ height: isShaped ? height : "auto" }}
    >
      <div
        ref={typingRef}
        inert={isInCall || undefined}
        className={cn(
          "px-1 pt-1 pb-2 transition-opacity duration-200",
          isShaped && "absolute inset-x-0 bottom-0",
          isInCall && "opacity-0",
        )}
      >
        {children}
      </div>
      {isShaped && (
        <div
          className={cn(
            "absolute inset-0 overflow-hidden rounded-3xl",
            !isInCall && "pointer-events-none",
          )}
        >
          <CallLight />
          <AnimatePresence>
            {isInCall && (
              <m.div
                key="call"
                className="absolute inset-0"
                initial={HIDDEN}
                animate={SHOWN}
                exit={HIDDEN}
                transition={CHANGE}
              >
                <CallBox sizeRef={callRef} onEnd={onEndCall} />
              </m.div>
            )}
          </AnimatePresence>
        </div>
      )}
    </m.div>
  );
}
