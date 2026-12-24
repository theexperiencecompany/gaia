import type Animated from "react-native-reanimated";
import type { AnimatedRef, SharedValue } from "react-native-reanimated";
import {
  scrollTo,
  useAnimatedReaction,
  useScrollOffset,
  useSharedValue,
  withRepeat,
  withSpring,
  withTiming,
} from "react-native-reanimated";
import { scheduleOnUI } from "react-native-worklets";
import type { FooterSpace } from "@/ui/FloatingFooter";
import type { Motion } from "../motion";

/** A keyboard further than this from where it is going is on its way there. */
const ON_ITS_WAY = 20;
/** A move sent back halfway may run this far past its place before it settles. */
const PAST_ITS_PLACE = 80;
/** One try at standing on a place. The next one starts by itself. */
const TRY_MS = 60;
/** The view is where it should be, give or take what a screen rounds off. */
const IS_THERE = 1;

export interface ThreadShape {
  /** What can be seen of the thread, from under the header to the edge of the screen. */
  height: number;
  /** Room the footer takes over the thread's end. */
  footer: number;
  /** How far the keyboard is up, or will be. */
  lift: number;
}

/** A place in the thread; or stay; or where they were before the keyboard came. */
export type Destination = number | "here" | "beforeKeyboard";

/** While the keyboard travels, the thread goes from one place to the other in step with it. */
interface Leg {
  fromLift: number;
  toLift: number;
  from: number;
  to: number;
}

export interface ThreadMover {
  offset: SharedValue<number>;
  /** Where it rests, or is on its way to. */
  rest: SharedValue<number>;
  /** The thread is never shorter than this, however few rows are left, so the view cannot fall. */
  floor: SharedValue<number>;
  /** Room under the last row, to read it clear of the footer. */
  clearance: SharedValue<number>;
  /** 1 while they read by hand, and what is over the view may be seen. */
  reveal: SharedValue<number>;
  go: (
    to: Destination,
    shape: ThreadShape,
    motion: Motion,
    isInstant: boolean,
  ) => void;
  /** A finger took over. */
  stop: () => void;
  setReveal: (isRevealed: boolean, motion: Motion) => void;
  /** Remembers this place, to come back to when the keyboard goes. */
  markPlace: () => void;
}

/**
 * Moves the thread, all of it on the UI thread. How long the thread is changes once before a move
 * and once after it, never during it: laying it out on every frame costs frames.
 */
export function useThreadMover(
  scrollRef: AnimatedRef<Animated.ScrollView>,
  { lift }: FooterSpace,
): ThreadMover {
  const offset = useScrollOffset(scrollRef);
  const rest = useSharedValue(0);
  const floor = useSharedValue(0);
  const floorAtRest = useSharedValue(0);
  const clearance = useSharedValue(0);
  const reveal = useSharedValue(0);
  const beforeKeyboard = useSharedValue<number | null>(null);
  const isMoving = useSharedValue(false);
  const isTravelling = useSharedValue(false);
  /** Jumping to `rest`, which works only once the room under the thread has been laid out. */
  const isLanding = useSharedValue(false);
  const travelled = useSharedValue(0);
  const leg = useSharedValue<Leg | null>(null);
  /** Where the last frame of a move put the view. */
  const at = useSharedValue(0);

  const arrive = () => {
    "worklet";
    isMoving.set(false);
    isTravelling.set(false);
    // Ends the tries, which would otherwise go on for good.
    if (isLanding.get()) travelled.set(rest.get());
    isLanding.set(false);
    leg.set(null);
    floor.set(floorAtRest.get());
  };

  useAnimatedReaction(
    () => {
      if (isLanding.get()) {
        // Read so that every frame of a try runs this again.
        travelled.get();
        const to = rest.get();
        return { to, isThere: Math.abs(offset.get() - to) < IS_THERE };
      }
      const now = lift.get();
      const under = leg.get();
      if (under) {
        const share = (now - under.fromLift) / (under.toLift - under.fromLift);
        if (share > 0.999) return { to: under.to, isThere: true };
        const reached = Math.max(0, share);
        return {
          to: under.from + (under.to - under.from) * reached,
          isThere: false,
        };
      }
      return isTravelling.get()
        ? { to: travelled.get(), isThere: false }
        : null;
    },
    (frame) => {
      if (!frame) return;
      at.set(frame.to);
      scrollTo(scrollRef, 0, frame.to, false);
      if (frame.isThere) arrive();
    },
  );

  const placeOf = (destination: Destination, here: number): number => {
    "worklet";
    if (typeof destination === "number") return destination;
    if (destination === "beforeKeyboard") return beforeKeyboard.get() ?? here;
    return isMoving.get() ? rest.get() : here;
  };

  const standOn = (to: number) => {
    "worklet";
    leg.set(null);
    isMoving.set(true);
    isTravelling.set(false);
    isLanding.set(true);
    travelled.set(to - 0.5);
    travelled.set(withRepeat(withTiming(to, { duration: TRY_MS }), -1));
  };

  const followKeyboard = (from: number, to: number, toLift: number) => {
    "worklet";
    isMoving.set(true);
    isTravelling.set(false);
    isLanding.set(false);
    // Ends a spring still settling, whose end would be taken for the end of this.
    travelled.set(from);
    at.set(from);
    leg.set({ fromLift: lift.get(), toLift, from, to });
  };

  const travelTo = (to: number, here: number, motion: Motion) => {
    "worklet";
    // Set only from standing still: a spring already under way hands its speed to the next.
    if (!isTravelling.get()) travelled.set(here);
    at.set(here);
    leg.set(null);
    isMoving.set(true);
    isLanding.set(false);
    isTravelling.set(true);
    travelled.set(
      withSpring(to, motion.travel, (isDone) => {
        if (isDone) arrive();
      }),
    );
  };

  const go: ThreadMover["go"] = (destination, shape, motion, isInstant) => {
    "worklet";
    const here = isMoving.get() ? at.get() : offset.get();
    const to = placeOf(destination, here);
    clearance.set(shape.footer);
    floorAtRest.set(to + shape.height);
    if (destination === "here") {
      floor.set(Math.max(to, here) + shape.height);
      return;
    }

    const isOnItsWay = isMoving.get() && rest.get() === to;
    rest.set(to);
    const isThere = !isMoving.get() && Math.abs(here - to) < 1;
    floor.set(
      isThere
        ? to + shape.height
        : Math.max(to, here) + shape.height + PAST_ITS_PLACE,
    );
    // Not there yet, it has nowhere to glide from: the jump goes to the new place instead.
    if (isInstant || isLanding.get()) {
      standOn(to);
      return;
    }
    if (Math.abs(lift.get() - shape.lift) > ON_ITS_WAY) {
      if (!isOnItsWay || leg.get()?.toLift !== shape.lift)
        followKeyboard(here, to, shape.lift);
      return;
    }
    if (isThere || (isOnItsWay && isTravelling.get())) return;
    travelTo(to, here, motion);
  };

  const stop = () => {
    "worklet";
    isMoving.set(false);
    isTravelling.set(false);
    isLanding.set(false);
    leg.set(null);
    travelled.set(offset.get());
  };
  const markPlace = () => {
    "worklet";
    beforeKeyboard.set(isMoving.get() ? rest.get() : offset.get());
  };

  return {
    offset,
    rest,
    floor,
    clearance,
    reveal,
    go: (...move) => scheduleOnUI(go, ...move),
    stop: () => scheduleOnUI(stop),
    setReveal: (isRevealed, { fade }) =>
      reveal.set(withTiming(isRevealed ? 1 : 0, fade)),
    markPlace: () => scheduleOnUI(markPlace),
  };
}
