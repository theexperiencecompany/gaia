import { type RefObject, useEffect, useRef, useState } from "react";
import type { MascotLook } from "@/features/mascot/config/mascot";
import {
  createMascotPlayer,
  type MascotPlayer,
} from "@/features/mascot/lib/player";
import { followPointer } from "@/features/mascot/lib/pointer";
import { lookKey } from "@/features/mascot/utils/composeLook";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";

/** How far from its middle, in balls, the pointer has GAIA looking as far as it can. */
const FULL_LOOK_BALLS = 1.6;

/** Turn GAIA towards the pointer wherever it is on the page. */
function watchPointer(player: MascotPlayer, canvas: HTMLCanvasElement) {
  return followPointer((x, y) => {
    const box = canvas.getBoundingClientRect();
    const dx = x - (box.left + box.width / 2);
    // The ball sits below the canvas's middle: the room above it is for hats.
    const dy = y - (box.top + box.height * 0.608);
    const distance = Math.hypot(dx, dy) || 1;
    const reach = Math.min(1, distance / (box.width / 1.8) / FULL_LOOK_BALLS);
    player.lookTowards((dx / distance) * reach, (dy / distance) * reach);
  });
}

/** Animate only what is on screen. */
function runWhileVisible(player: MascotPlayer, canvas: HTMLCanvasElement) {
  const observer = new IntersectionObserver(([entry]) =>
    player.setRunning(entry.isIntersecting),
  );
  observer.observe(canvas);
  return () => observer.disconnect();
}

const isSecret = (target: EventTarget | null) =>
  target instanceof HTMLInputElement && target.type === "password";

/** Look away while a password or a key is typed. */
function respectSecrets(player: MascotPlayer) {
  const onFocus = (event: FocusEvent) =>
    player.lookAway(isSecret(event.target));
  const onBlur = (event: FocusEvent) =>
    player.lookAway(isSecret(event.relatedTarget));
  document.addEventListener("focusin", onFocus);
  document.addEventListener("focusout", onBlur);
  return () => {
    document.removeEventListener("focusin", onFocus);
    document.removeEventListener("focusout", onBlur);
  };
}

/** Bring the canvas's GAIA to life; not ready until it is dressed and can be shown. */
export function useMascotPlayer(
  canvasRef: RefObject<HTMLCanvasElement | null>,
  look: MascotLook,
  activity: MascotActivity,
): { isReady: boolean; player: MascotPlayer | null } {
  const [player, setPlayer] = useState<MascotPlayer | null>(null);
  const [isReady, setIsReady] = useState(false);
  const lookRef = useRef(look);
  const key = lookKey(look);

  // Declared first, so the effects below read what this render was given.
  useEffect(() => {
    lookRef.current = look;
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let left = false;
    const undo: (() => void)[] = [];
    createMascotPlayer(canvas)
      .then((created) => {
        undo.push(created.destroy);
        if (left) {
          created.destroy();
          return;
        }
        undo.push(
          watchPointer(created, canvas),
          runWhileVisible(created, canvas),
          respectSecrets(created),
        );
        setPlayer(created);
      })
      // The still stays up in its place.
      .catch((error: unknown) =>
        console.error("[mascot] GAIA did not come to life", error),
      );
    return () => {
      left = true;
      for (const stop of undo.reverse()) stop();
    };
  }, [canvasRef]);

  // Keyed by the look's identity: the object itself is new on every render.
  useEffect(() => {
    if (!player) return;
    player
      .setLook(lookRef.current)
      .then(() => {
        setIsReady(true);
      })
      .catch((error: unknown) =>
        console.error("[mascot] a look did not load", error),
      );
  }, [player, key]);

  const { state, sky, date, app, dropped, sign, mood, pixels } = activity;
  const { paper } = activity;
  const paperSrc = paper?.src;
  const paperSize = paper?.size ?? 0;
  const paperMood = paper?.mood ?? "";
  const paperTurns = paper?.turns;
  const day = date?.day;
  const month = date?.month;
  useEffect(() => {
    player?.setActivity({
      state,
      sky,
      date: day && month ? { day, month } : undefined,
      app,
      dropped,
      paper: paperSrc
        ? {
            src: paperSrc,
            size: paperSize,
            mood: paperMood,
            turns: paperTurns,
          }
        : undefined,
      sign,
      mood,
      pixels,
    });
  }, [
    player,
    state,
    sky,
    day,
    month,
    app,
    dropped,
    paperSrc,
    paperSize,
    paperMood,
    paperTurns,
    sign,
    mood,
    pixels,
  ]);

  return { isReady, player };
}
