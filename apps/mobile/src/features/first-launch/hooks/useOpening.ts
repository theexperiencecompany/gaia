import { createPicture, type SkPicture } from "@shopify/react-native-skia";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  type FrameInfo,
  type SharedValue,
  useFrameCallback,
  useSharedValue,
} from "react-native-reanimated";
import { scheduleOnRN, scheduleOnUI } from "react-native-worklets";
import type { Gaze } from "@/features/mascot/components/MascotCanvas";
import type { Layout } from "../lib/layout";
import {
  advance,
  BEATS,
  type Cue,
  createWorld,
  finish,
  hop,
  isCalm,
  jumpTo,
  refit,
  setWaiting,
  skip,
  tip,
  type World,
  watch,
} from "../lib/opening";
import { type Brushes, makeBrushes, paint } from "../lib/paint";
import { type Point, wordPoints } from "../lib/shapes";
import { musicTime, playMusic } from "../lib/sound";
import type { Tilt } from "../lib/tilt";

/** Where GAIA is and how it is pressed, this frame. */
export interface Pose {
  x: number;
  y: number;
  d: number;
  show: number;
  squash: number;
}

interface Heard {
  time: number;
  at: number;
}

const LISTEN_MS = 200;
/** Only a small lag is the player's; more than this and one of the two was moved. */
const MOST_LAG_S = 0.5;
/** With nothing moving but the light in the glass, half the frames look the same. */
const CALM_FRAME_S = 1 / 31;
/** The app was away, not slow. */
const LONGEST_FRAME_S = 0.25;
const EYES_STILL = 0.002;

/** Stretch or shorten a frame a little until the picture is where the music is. */
function withMusic(seconds: number, t: number, heard: Heard | null): number {
  "worklet";
  if (!heard || t >= BEATS.land) return seconds;
  const lag = heard.time + (Date.now() - heard.at) / 1000 - t;
  if (Math.abs(lag) > MOST_LAG_S) return seconds;
  return seconds + Math.max(-seconds / 2, Math.min(seconds / 2, lag * 0.1));
}

interface OpeningOptions {
  layout: Layout;
  /** Whether time passes. */
  isMoving: boolean;
  /** The second it starts at; null is the finished window straight away. */
  from: number | null;
  slowness: number;
  /** The colour the room turns into when GAIA lands; null leaves it night. */
  page: string | null;
  /** Whether the screen is the one in front. */
  isInFront: boolean;
  onCue: (cue: Cue) => void;
  onBroken: (message: string) => void;
}

export interface Opening {
  picture: SharedValue<SkPicture>;
  pose: SharedValue<Pose>;
  eyes: SharedValue<Gaze>;
  /** The top of the window. */
  top: SharedValue<number>;
  /** Set it going, and the music with it. */
  start: () => void;
  skip: () => void;
  hop: () => void;
  watch: (at: Point) => void;
  setWaiting: (isWaiting: boolean) => void;
  /** Tip the light; for the UI thread, where the phone's sensor is heard. */
  tip: (tilt: Tilt) => void;
}

const emptyPicture = () => createPicture(() => undefined);

/** The whole opening, frame by frame on the UI thread. React only hears its cues. */
export function useOpening({
  layout,
  isMoving,
  from,
  slowness,
  page,
  isInFront,
  onCue,
  onBroken,
}: OpeningOptions): Opening {
  const [first] = useState(() => createWorld(layout, wordPoints()));
  const [nothing] = useState(emptyPicture);
  // The word stays where it is while the window finds its height, and so do the brushes.
  const { left, top: wordTop, scale } = layout.word;
  const brushes = useMemo<Brushes>(
    () => makeBrushes({ left, top: wordTop, scale }, page),
    [left, wordTop, scale, page],
  );
  const world = useSharedValue<World>(first);
  const picture = useSharedValue<SkPicture>(nothing);
  const pose = useSharedValue<Pose>({ x: 0, y: 0, d: 1, show: 0, squash: 0 });
  const eyes = useSharedValue<Gaze>({ x: 0, y: 0 });
  const top = useSharedValue(layout.box.y);
  const isGoing = useSharedValue(false);
  const heard = useSharedValue<Heard | null>(null);
  const paintedAt = useSharedValue(0);

  const publish = useCallback(
    (now: World) => {
      "worklet";
      const { gaia, squash } = now;
      pose.set({
        x: gaia.x.now,
        y: gaia.y.now,
        d: gaia.d.now,
        show: gaia.show.now,
        squash,
      });
      top.set(now.boxY.now);
      const [x, y] = [now.eyes.x.now, now.eyes.y.now];
      const seen = eyes.get();
      if (Math.abs(seen.x - x) + Math.abs(seen.y - y) > EYES_STILL)
        eyes.set({ x, y });
      for (const cue of now.cues) scheduleOnRN(onCue, cue);
      now.cues = [];
      if (isCalm(now) && now.t - paintedAt.get() < CALM_FRAME_S) return;
      paintedAt.set(now.t);
      picture.set(paint(now, brushes));
    },
    [pose, top, eyes, picture, paintedAt, brushes, onCue],
  );

  /** Whatever breaks here breaks on the UI thread, where no boundary of React's would see it. */
  const change = useCallback(
    (act: (now: World) => void) => {
      "worklet";
      try {
        const now = world.get();
        act(now);
        publish(now);
      } catch (error) {
        isGoing.set(false);
        scheduleOnRN(onBroken, String(error));
      }
    },
    [world, publish, isGoing, onBroken],
  );

  /** Something happened. The next frame shows it, so a flurry of touches costs no more than one. */
  const tell = useCallback(
    (act: (now: World) => void) => {
      "worklet";
      if (isGoing.get()) act(world.get());
      else change(act);
    },
    [isGoing, world, change],
  );

  const onFrame = useCallback(
    ({ timeSincePreviousFrame }: FrameInfo) => {
      "worklet";
      if (!isGoing.get() || timeSincePreviousFrame === null) return;
      const seconds = Math.min(
        LONGEST_FRAME_S,
        timeSincePreviousFrame / 1000 / slowness,
      );
      change((now) => {
        "worklet";
        advance(now, withMusic(seconds, now.t, heard.get()));
      });
    },
    [isGoing, slowness, change, heard],
  );
  const frames = useFrameCallback(onFrame, false);
  useEffect(() => {
    frames.setActive(isMoving && isInFront);
    return () => frames.setActive(false);
  }, [frames, isMoving, isInFront]);

  useEffect(() => {
    scheduleOnUI(change, (now: World) => {
      "worklet";
      refit(now, layout, isMoving);
      if (from === null && (!isMoving || now.t === 0)) finish(now);
      paintedAt.set(0);
    });
  }, [change, layout, isMoving, from, paintedAt]);

  const start = useCallback(() => {
    scheduleOnUI(change, (now: World) => {
      "worklet";
      jumpTo(now, from ?? 0);
      isGoing.set(true);
    });
    if (from !== null) playMusic(from);
  }, [change, from, isGoing]);

  // The music starts a moment after it is told to, and the picture is what can give way.
  useEffect(() => {
    if (!isMoving || from === null || slowness !== 1) return;
    const timer = setInterval(() => {
      const time = musicTime();
      if (time !== null) heard.set({ time, at: Date.now() });
      if (time !== null && time > BEATS.land) clearInterval(timer);
    }, LISTEN_MS);
    return () => clearInterval(timer);
  }, [heard, isMoving, from, slowness]);

  const skipAhead = useCallback(() => {
    scheduleOnUI(change, (now: World) => {
      "worklet";
      if (!isGoing.get() || !skip(now)) return;
      heard.set(null);
      scheduleOnRN(playMusic, now.t);
    });
  }, [change, heard, isGoing]);

  const tipLight = useCallback(
    (tilt: Tilt) => {
      "worklet";
      tip(world.get(), tilt);
    },
    [world],
  );

  return {
    picture,
    pose,
    eyes,
    top,
    start,
    skip: skipAhead,
    hop: () => scheduleOnUI(tell, hop),
    tip: tipLight,
    watch: (at) =>
      scheduleOnUI(tell, (now: World) => {
        "worklet";
        watch(now, at);
      }),
    setWaiting: (isWaiting) =>
      scheduleOnUI(tell, (now: World) => {
        "worklet";
        setWaiting(now, isWaiting);
      }),
  };
}
