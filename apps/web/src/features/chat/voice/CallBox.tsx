"use client";

import { Cancel01Icon, Mic02Icon, MicOff02Icon } from "@icons";
import { useIsPresent } from "motion/react";
import {
  type ReactNode,
  type RefObject,
  useEffect,
  useEffectEvent,
} from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { CallGaia } from "@/features/chat/voice/CallGaia";
import type { CallPhase } from "@/features/chat/voice/callState";
import { type Letters, Said } from "@/features/chat/voice/Said";
import { useCall, useCallControls } from "@/stores/voiceModeStore";
import styles from "./voice.module.css";

/** One line is large, a few are smaller, a page of them is easy to read. */
const LETTERS: Letters = [
  [26, 44],
  [20, 125],
  [17, Number.POSITIVE_INFINITY],
];
const HINTS: Partial<Record<CallPhase, string>> = {
  connecting: "One moment",
  waiting: "I'm listening",
};

function CallButton({
  label,
  isDisabled,
  onPress,
  children,
}: Readonly<{
  label: string;
  isDisabled?: boolean;
  onPress: () => void;
  children: ReactNode;
}>) {
  return (
    <GaiaButton
      isIconOnly
      variant="default-soft"
      tone="muted"
      className="size-9 min-w-9"
      aria-label={label}
      isDisabled={isDisabled}
      onPress={onPress}
    >
      {children}
    </GaiaButton>
  );
}

interface CallBoxProps {
  /** As tall as the box should be. */
  sizeRef: RefObject<HTMLDivElement | null>;
  onEnd: () => void;
}

/**
 * What the message box holds in a call: your words, GAIA standing in the light, and nothing to type with.
 * The words hang from its top and GAIA stands on its bottom, so neither jumps while the box makes room.
 */
export function CallBox({ sizeRef, onEnd }: Readonly<CallBoxProps>) {
  const { phase, heard, isMuted } = useCall();
  const controls = useCallControls();
  // As the call ends GAIA leaves at once, while the rest of this fades.
  const isHere = useIsPresent();
  const MicIcon = isMuted ? MicOff02Icon : Mic02Icon;
  const hint = isMuted ? "You're muted" : HINTS[phase];

  const leave = useEffectEvent((event: KeyboardEvent) => {
    if (event.key === "Escape" && !event.defaultPrevented) onEnd();
  });
  useEffect(() => {
    if (!isHere) return;
    const listen = (event: KeyboardEvent) => leave(event);
    addEventListener("keydown", listen);
    return () => removeEventListener("keydown", listen);
  }, [isHere]);

  return (
    <>
      {/* Its room is kept all through the call, so the box only moves for more lines. */}
      <div ref={sizeRef} className="pb-29">
        <div
          className={`${styles.said} flex min-h-13 flex-col justify-end overflow-hidden px-5 pt-4`}
        >
          {heard ? (
            <Said text={heard} letters={LETTERS} className="text-ink-strong" />
          ) : (
            <p className="flex-1 text-lg text-ink-muted">{hint}</p>
          )}
        </div>
      </div>
      <div className={`${styles.ground} absolute inset-x-0 bottom-0 h-29`}>
        {isHere && <CallGaia />}
      </div>
      <div className="absolute inset-x-3 bottom-2 flex justify-between">
        <CallButton
          label={isMuted ? "Unmute" : "Mute"}
          isDisabled={!controls}
          onPress={() => controls?.toggleMute()}
        >
          <MicIcon className="size-5" />
        </CallButton>
        <CallButton label="End voice" onPress={onEnd}>
          <Cancel01Icon className="size-5" />
        </CallButton>
      </div>
    </>
  );
}
