import { useEffect, useRef, useState } from "react";
import type {
  PhoneMessage,
  TimedMessage,
} from "@/features/landing/components/phone/messages.types";

/** The chats' timings are written in 60ths of a second. */
const FRAME_MS = 1000 / 60;
/** Every message is at rest this long after it lands. */
const REST_FRAMES = 110;
const AT_REST = 9999;

export const clamp01 = (value: number) => Math.min(1, Math.max(0, value));
export const lerp = (from: number, to: number, share: number) =>
  from + (to - from) * share;

/** Fast at first and easing out, done after `length` frames. */
export const easeOut = (frames: number, length: number) =>
  1 - (1 - clamp01(frames / length)) ** 3;

/** Where a spring with no bounce counts as at rest: within half a percent. */
const SPRING_REST = 7.43;

/** A spring with no bounce, at rest after `length` frames. */
export function settle(frames: number, length: number): number {
  if (frames <= 0) return 0;
  if (frames >= length) return 1;
  const x = (SPRING_REST * frames) / length;
  return 1 - Math.exp(-x) * (1 + x);
}

interface Moments {
  entered: number;
  /** Null while its dots show. */
  landed: number | null;
  hadDots: boolean;
}

interface Ages {
  frame: number;
  byId: ReadonlyMap<string, Pick<TimedMessage, "enterFrames" | "revealFrames">>;
}

const NOTHING_YET: Ages = { frame: 0, byId: new Map() };

/** Ages every message frame by frame while something moves, then stops until the next one. */
export function useMessageAges(
  messages: readonly PhoneMessage[],
  isPlaying: boolean,
): { timed: TimedMessage[]; frame: number } {
  const momentsRef = useRef(new Map<string, Moments>());
  const [ages, setAges] = useState(NOTHING_YET);

  useEffect(() => {
    if (!isPlaying) return;
    const now = performance.now();
    const before = momentsRef.current;
    const moments = new Map<string, Moments>();
    for (const { id, isTyping = false } of messages) {
      const known = before.get(id);
      moments.set(id, {
        entered: known?.entered ?? now,
        landed: isTyping ? null : (known?.landed ?? now),
        hadDots: isTyping || (known?.hadDots ?? false),
      });
    }
    momentsRef.current = moments;

    const isCalm = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    const since = (moment: number, time: number) =>
      isCalm ? AT_REST : Math.max(0, time - moment) / FRAME_MS;
    const isWaiting = messages.some(({ isTyping }) => isTyping);
    let request = 0;
    const tick = (time: number) => {
      setAges({
        frame: isCalm ? 0 : time / FRAME_MS,
        byId: new Map(
          [...moments].map(([id, { entered, landed, hadDots }]) => [
            id,
            {
              enterFrames: since(entered, time),
              revealFrames:
                hadDots && landed !== null ? since(landed, time) : undefined,
            },
          ]),
        ),
      });
      const isMoving = isWaiting || (time - now) / FRAME_MS < REST_FRAMES;
      if (isMoving && !isCalm) request = requestAnimationFrame(tick);
    };
    request = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(request);
  }, [messages, isPlaying]);

  return {
    frame: ages.frame,
    timed: messages.map((message) => ({
      ...message,
      enterFrames: 0,
      ...ages.byId.get(message.id),
    })),
  };
}
