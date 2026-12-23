import {
  type RestingPlace,
  type Row,
  restingPlace,
} from "@gaia/shared/onboarding/restingPlace";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { Keyboard, type LayoutChangeEvent, type View } from "react-native";
import Animated, {
  type SharedValue,
  scrollTo,
  useAnimatedReaction,
  useAnimatedRef,
  useScrollOffset,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import {
  FOOTER_GAP_ABOVE,
  FOOTER_GAP_BELOW,
  type FooterSpace,
} from "@/ui/FloatingFooter";
import { SETTLE, useMotion } from "../motion";

const SETTLE_MS = 420;
/** Let go this close to the resting place, and the thread finishes the way there. */
const NEARLY_THERE = 56;

export interface ThreadRowHandle {
  view: View;
  canStart: boolean;
}

interface RestingThreadOptions {
  /** Names the step; a new one always takes the view. */
  stepKey: string;
  headerSpace: number;
  space: FooterSpace;
  /** Room kept for a button that is not there yet, so its coming moves nothing. */
  reservedFooter: number;
  /** Something is being written: with its keyboard away, the thread stays where it was. */
  isWriting: React.RefObject<boolean>;
}

export interface RestingThread {
  scrollRef: ReturnType<typeof useAnimatedRef<Animated.ScrollView>>;
  contentRef: React.RefObject<View | null>;
  /** Room under the last row, over what the footer needs. */
  tail: SharedValue<number>;
  /** Rows above this are out of sight while the thread is at rest. */
  veilLine: SharedValue<number>;
  /** They are scrolling by hand, away from the resting place. */
  isReading: boolean;
  register: (row: ThreadRowHandle) => () => void;
  topOf: (view: View) => number;
  returnToRest: () => void;
  onViewport: (event: LayoutChangeEvent) => void;
  onContentResize: () => void;
  onDragStart: () => void;
  onDragEnd: () => void;
}

/**
 * Keeps a conversation at its resting place (see restingPlace). Only one thing moves it at a
 * time: a settle, the keyboard on every one of its frames, or a finger, which always wins.
 */
export function useRestingThread({
  stepKey,
  headerSpace,
  space,
  reservedFooter,
  isWriting,
}: RestingThreadOptions): RestingThread {
  const { slowness, isStill } = useMotion();
  const scrollRef = useAnimatedRef<Animated.ScrollView>();
  const contentRef = useRef<View>(null);
  const rows = useRef(new Set<ThreadRowHandle>());
  const viewport = useRef(0);
  const keyboardLift = useRef(0);
  const hasRested = useRef(false);
  const readingNow = useRef(false);
  const [isReading, setIsReading] = useState(false);

  const offset = useScrollOffset(scrollRef);
  const tail = useSharedValue(0);
  const veilLine = useSharedValue(0);
  const rest = useSharedValue(0);
  // A settle drives `position`; the keyboard moves between `below` and `above` as it lifts.
  const position = useSharedValue(0);
  const isSettling = useSharedValue(false);
  const isWithKeyboard = useSharedValue(false);
  const below = useSharedValue(0);
  const above = useSharedValue(0);
  const fullLift = useSharedValue(0);

  useAnimatedReaction(
    () => {
      if (isWithKeyboard.get() && fullLift.get() > 0) {
        const share = Math.min(1, space.lift.get() / fullLift.get());
        return below.get() + (above.get() - below.get()) * share;
      }
      return isSettling.get() ? position.get() : null;
    },
    (to) => {
      if (to !== null) scrollTo(scrollRef, 0, to, false);
    },
  );

  const topOf = (view: View) => {
    let top = 0;
    if (contentRef.current)
      view.measureLayout(contentRef.current, (_x, y) => {
        top = y;
      });
    return top;
  };
  const measureRows = (): Row[] => {
    const content = contentRef.current;
    if (!content) return [];
    const measured: Row[] = [];
    for (const { view, canStart } of rows.current)
      view.measureLayout(content, (_x, y, _width, height) => {
        if (height > 0) measured.push({ top: y, bottom: y + height, canStart });
      });
    return measured;
  };
  const findPlace = (lift: number): RestingPlace | null => {
    const footer =
      Math.max(lift > 0 ? 0 : reservedFooter, space.height.get()) +
      space.rest +
      lift +
      FOOTER_GAP_ABOVE;
    return restingPlace(measureRows(), viewport.current - headerSpace - footer);
  };

  const settle = (isInstant = false) => {
    if (viewport.current === 0) return;
    const place = findPlace(keyboardLift.current);
    if (!place) return;
    // The room is measured with the footer kept; what is not there yet becomes tail.
    const kept = Math.max(0, reservedFooter - space.height.get());
    tail.set(place.tail + (keyboardLift.current > 0 ? 0 : kept));
    veilLine.set(place.anchorTop);
    // Already on the way there: starting again would be felt as a second move.
    const isOnItsWay = isSettling.get() && rest.get() === place.anchorTop;
    rest.set(place.anchorTop);
    const isFirst = !hasRested.current;
    hasRested.current = true;
    const isThere = Math.abs(offset.get() - place.anchorTop) < 1;
    if (!isFirst && (isThere || isOnItsWay)) return;
    isWithKeyboard.set(false);
    position.set(offset.get());
    isSettling.set(true);
    position.set(
      withTiming(
        place.anchorTop,
        {
          duration: isInstant || isFirst || isStill ? 1 : SETTLE_MS * slowness,
          easing: SETTLE,
        },
        (hasFinished) => {
          if (hasFinished) isSettling.set(false);
        },
      ),
    );
  };

  /** Keep the place while rows come and go, by making up the room they took. */
  const hold = () => {
    const rowsNow = measureRows();
    if (rowsNow.length === 0) return;
    const end = Math.max(...rowsNow.map(({ bottom }) => bottom));
    const room = viewport.current - headerSpace;
    tail.set(Math.max(0, room - (end - offset.get())));
  };

  const stopReading = () => {
    readingNow.current = false;
    setIsReading(false);
  };
  const returnToRest = () => {
    stopReading();
    settle();
  };

  const takeStep = useEffectEvent(() => {
    stopReading();
    // The keyboard that sent the last answer is on its way out; one move covers both.
    keyboardLift.current = 0;
    requestAnimationFrame(() => settle());
  });
  useEffect(() => takeStep(), [stepKey]);

  const follow = useEffectEvent((height: number) => {
    const lift = Math.max(0, height + FOOTER_GAP_BELOW - space.rest);
    const isOpening = keyboardLift.current === 0;
    keyboardLift.current = lift;
    if (readingNow.current) return;
    const place = findPlace(lift);
    if (!place) return;
    if (isOpening) below.set(offset.get());
    tail.set(place.tail);
    veilLine.set(place.anchorTop);
    isSettling.set(false);
    fullLift.set(lift);
    above.set(
      isOpening
        ? place.anchorTop
        : withTiming(place.anchorTop, { duration: 160 }),
    );
    isWithKeyboard.set(true);
  });
  const letGo = useEffectEvent(() => {
    keyboardLift.current = 0;
    if (readingNow.current || !isWithKeyboard.get()) return;
    veilLine.set(below.get());
  });
  const afterKeyboard = useEffectEvent(() => {
    isWithKeyboard.set(false);
    if (readingNow.current) return;
    if (isWriting.current) hold();
    else settle();
  });
  useEffect(() => {
    const listeners = [
      Keyboard.addListener("keyboardWillShow", ({ endCoordinates }) =>
        follow(endCoordinates.height),
      ),
      Keyboard.addListener("keyboardDidShow", ({ endCoordinates }) =>
        follow(endCoordinates.height),
      ),
      Keyboard.addListener("keyboardWillHide", () => letGo()),
      Keyboard.addListener("keyboardDidHide", () => afterKeyboard()),
    ];
    return () => {
      for (const listener of listeners) listener.remove();
    };
  }, []);

  const adjust = () => {
    if (readingNow.current || !hasRested.current) return;
    if (keyboardLift.current > 0)
      follow(keyboardLift.current + space.rest - FOOTER_GAP_BELOW);
    else if (isWriting.current) hold();
    else settle();
  };

  return {
    scrollRef,
    contentRef,
    tail,
    veilLine,
    isReading,
    register: (row) => {
      rows.current.add(row);
      return () => rows.current.delete(row);
    },
    topOf,
    returnToRest,
    onViewport: ({ nativeEvent }) => {
      const { height } = nativeEvent.layout;
      if (height === viewport.current) return;
      viewport.current = height;
      settle(true);
    },
    onContentResize: adjust,
    onDragStart: () => {
      isSettling.set(false);
      isWithKeyboard.set(false);
      readingNow.current = true;
      veilLine.set(0);
    },
    onDragEnd: () => {
      if (!readingNow.current) return;
      if (Math.abs(offset.get() - rest.get()) < NEARLY_THERE) returnToRest();
      else setIsReading(true);
    },
  };
}
