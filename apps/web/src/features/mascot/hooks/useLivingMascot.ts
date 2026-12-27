import type { Gaze } from "@shared/mascot/act.types";
import { lookKey } from "@shared/mascot/composeLook";
import type { MascotLook } from "@shared/mascot/options";
import { wakeMascot } from "@shared/sign-in/mascot";
import type {
  HandsFullActivity,
  MascotHandle,
} from "@shared/sign-in/mascot.types";
import { type RefObject, useEffect, useRef, useState } from "react";
import { MASCOT_FILES } from "@/features/mascot/config/files";
import { createDresser } from "@/features/mascot/lib/dresser";
import { createHands, showable } from "@/features/mascot/lib/hands";
import { followPointer } from "@/features/mascot/lib/pointer";
import { createTurns } from "@/features/mascot/lib/turns";
import { heardVoice } from "@/features/mascot/lib/voice";

const takeTurn = createTurns();

/** How far from its middle, in balls, the pointer has GAIA looking as far as it can. */
const FULL_LOOK_BALLS = 1.6;

/** Turn GAIA towards the pointer wherever it is on the page. */
const watchPointer = (mascot: MascotHandle, ball: HTMLElement) =>
  followPointer((clientX, clientY) => {
    const box = ball.getBoundingClientRect();
    const dx = clientX - (box.left + box.width / 2);
    const dy = clientY - (box.top + box.height / 2);
    const distance = Math.hypot(dx, dy) || 1;
    const reach = Math.min(1, distance / box.width / FULL_LOOK_BALLS);
    mascot.lookTowards((dx / distance) * reach, (dy / distance) * reach);
  });

/** Animate it only while it is on screen. */
function runWhileVisible(mascot: MascotHandle, ball: HTMLElement) {
  const observer = new IntersectionObserver(([entry]) =>
    mascot.run(entry.isIntersecting),
  );
  observer.observe(ball);
  return () => observer.disconnect();
}

interface Living {
  mascot: MascotHandle;
  dress: ReturnType<typeof createDresser>;
  fillHands: ReturnType<typeof createHands>;
  /** It is up and dressed, or will not be: the next one may wake. */
  finishTurn: () => void;
}

/** Bring the canvas's GAIA to life; not ready until it is dressed and can be shown. */
export function useLivingMascot(
  canvasRef: RefObject<HTMLCanvasElement | null>,
  ballRef: RefObject<HTMLElement | null>,
  look: MascotLook,
  activity: HandsFullActivity,
  /** Where it looks; left out, it follows the pointer. */
  gaze?: Gaze,
  onFeeling?: (mood: string) => void,
): { isReady: boolean; mascot: MascotHandle | null } {
  const [living, setLiving] = useState<Living | null>(null);
  const [isReady, setIsReady] = useState(false);
  const lookRef = useRef(look);
  const onFeelingRef = useRef(onFeeling);

  // Declared first, so the effects below read what this render was given.
  useEffect(() => {
    lookRef.current = look;
    onFeelingRef.current = onFeeling;
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let hasLeft = false;
    let awake: MascotHandle | null = null;
    const turn = takeTurn();
    turn.ready
      .then(() =>
        hasLeft
          ? null
          : wakeMascot(canvas, { ...MASCOT_FILES, sharesContext: true }),
      )
      .then((mascot) => {
        if (!mascot) return;
        if (hasLeft) {
          mascot.sleep();
          return;
        }
        awake = mascot;
        const dress = createDresser({
          // A look can still be loading when the page is left.
          wear: (...worn) => {
            if (!hasLeft) mascot.wear(...worn);
          },
        });
        const fillHands = createHands({
          grip: mascot.grip,
          give: (picture) => {
            if (!hasLeft) mascot.give(picture);
          },
        });
        mascot.tellTime(new Date().getHours());
        mascot.onFeeling((mood) => onFeelingRef.current?.(mood));
        setLiving({ mascot, dress, fillHands, finishTurn: turn.done });
      })
      // The still stays up in its place.
      .catch((error: unknown) => {
        turn.done();
        console.error("[mascot] GAIA did not come to life", error);
      });
    return () => {
      hasLeft = true;
      turn.done();
      awake?.sleep();
      setLiving(null);
      setIsReady(false);
    };
  }, [canvasRef]);

  const mascot = living?.mascot ?? null;
  const gazeX = gaze?.x;
  const gazeY = gaze?.y;
  useEffect(() => {
    const ball = ballRef.current;
    if (!mascot || !ball) return;
    if (gazeX === undefined || gazeY === undefined)
      return watchPointer(mascot, ball);
    mascot.lookTowards(gazeX, gazeY);
    return () => mascot.lookTowards(0, 0);
  }, [mascot, ballRef, gazeX, gazeY]);
  useEffect(() => {
    const ball = ballRef.current;
    if (!mascot || !ball) return;
    return runWhileVisible(mascot, ball);
  }, [mascot, ballRef]);

  // Keyed by the look's identity: the object itself is new on every render.
  const key = lookKey(look);
  useEffect(() => {
    living
      ?.dress(lookRef.current)
      .then((isDressed) => {
        // Otherwise a look picked since is on its way, and finishes the turn itself.
        if (!isDressed) return;
        setIsReady(true);
        living.finishTurn();
      })
      .catch((error: unknown) => {
        living.finishTurn();
        console.error("[mascot] a look did not load", error);
      });
  }, [living, key]);

  useEffect(() => {
    if (!living) return;
    living.mascot.act(showable(activity));
    living
      .fillHands(activity)
      .catch((error: unknown) =>
        console.error("[mascot] a picture did not load", error),
      );
  }, [living, activity]);

  const isListening = activity.state === "listening";
  useEffect(() => {
    if (!mascot || !isListening) return;
    let frame = 0;
    const listen = () => {
      mascot.hear(heardVoice.level);
      frame = requestAnimationFrame(listen);
    };
    listen();
    return () => {
      cancelAnimationFrame(frame);
      mascot.hear(0);
    };
  }, [mascot, isListening]);

  return { isReady, mascot };
}
