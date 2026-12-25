import { Canvas, Picture } from "@shopify/react-native-skia";
import { useIsFocused } from "expo-router";
import { StatusBar } from "expo-status-bar";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useEffectEvent,
  useMemo,
  useState,
} from "react";
import { type GestureResponderEvent, StyleSheet, View } from "react-native";
import Animated, { useAnimatedStyle } from "react-native-reanimated";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { createActor } from "@/features/mascot/lib/actor";
import { haptics } from "@/ui/haptics";
import { useIntroduction } from "../hooks/useIntroduction";
import { useOpening } from "../hooks/useOpening";
import { isPale, layOut, ROOM_COLOUR } from "../lib/layout";
import { BEATS, type Cue, SETTLES_AFTER } from "../lib/opening";
import {
  fadeOutMusic,
  loadMusic,
  playTouch,
  prepareSilence,
  useHasMusic,
} from "../lib/sound";
import { LaunchGaia } from "./LaunchGaia";
import { MeltingTitle } from "./MeltingTitle";
import { MuteButton } from "./MuteButton";
import { TiltSensor } from "./TiltSensor";
import { WINDOW_GUTTER, WindowContent } from "./WindowContent";

/** How tall the window is before what is in it was measured; nobody sees the difference. */
const USUAL_CONTENT = 510;
/** When no landing was heard of this long after it was due, the ways in come anyway. */
const PATIENCE_S = 2;
/** The screen before this one has faded out by then. */
const ARRIVES_MS = 260;

export interface LaunchProps {
  /** Whether the opening plays, or its end is simply there. */
  isFirst: boolean;
  /** Something elsewhere has to happen first: Apple, or Google. */
  isWaiting: boolean;
  /** The opening has begun: from now on it was seen, even if the app is closed halfway. */
  onBegin?: () => void;
  /** The ways in. */
  children: ReactNode;
  /** Something small, top left, once the window has settled. */
  corner?: ReactNode;
  /** The app's own page colour, which the room turns into when GAIA lands; without it, it stays night. */
  page?: string | null;
  /** GAIA has landed, and the room is the page. */
  onLanded?: () => void;
  rehearsal?: { at?: number; slowness?: number; isStill?: boolean };
}

/**
 * One line of light writes "hi", GAIA is the dot of the i, the line lets go of the word and
 * becomes a window, and GAIA drops onto it, which lights the glass and starts the introduction.
 */
export function LivingLaunch({
  isFirst,
  isCalm,
  isWaiting,
  onBegin,
  children,
  corner,
  page = null,
  onLanded,
  rehearsal: { at = 0, slowness = 1 } = {},
}: LaunchProps & { isCalm: boolean }) {
  const { width, height } = useSafeAreaFrame();
  const insets = useSafeAreaInsets();
  const isInFront = useIsFocused();
  const plays = isFirst && !isCalm;
  const [content, setContent] = useState(USUAL_CONTENT);
  const layout = useMemo(
    () => layOut({ width, height, insets, content }),
    [width, height, insets, content],
  );
  const [isOpen, setIsOpen] = useState(!plays || at > BEATS.land);
  const [isSettled, setIsSettled] = useState(
    !plays || at > BEATS.land + SETTLES_AFTER,
  );
  const [broken, setBroken] = useState<string | null>(null);
  if (broken !== null) throw new Error(broken);

  const [actor] = useState(() => createActor(slowness));
  useEffect(() => {
    actor.settleInto({ state: "idle", mood: plays ? "shut" : undefined });
    return actor.stop;
  }, [actor, plays]);

  const onCue = useCallback(
    (cue: Cue) => {
      switch (cue) {
        case "eyes":
          actor.settleInto({ state: "idle", mood: "neutral" });
          return;
        case "smile":
          actor.react({ mood: "beam", ms: 700 });
          return;
        case "fall":
          actor.react({ mood: "surprised", ms: 1500 });
          return;
        case "land":
          haptics.knock();
          actor.settleInto({ state: "idle" });
          actor.react(
            { mood: "shut", ms: 190 },
            { mood: "surprised", ms: 520 },
            { mood: "beam", ms: 900 },
          );
          return;
        case "hop":
          actor.react({ ...actor.current().activity, mood: "squint", ms: 170 });
          return;
        case "words":
          setIsOpen(true);
          return;
        case "settled":
          setIsSettled(true);
          return;
      }
    },
    [actor],
  );

  const opening = useOpening({
    layout,
    isMoving: !isCalm,
    from: plays ? at : null,
    slowness,
    page,
    isInFront,
    onCue,
    onBroken: setBroken,
  });
  const { start, setWaiting } = opening;
  const { title, settle } = useIntroduction({
    isOpen,
    isIntroducing: plays,
    slowness,
    actor,
  });

  const begin = useEffectEvent(() => {
    if (plays) onBegin?.();
    start();
  });
  useEffect(() => {
    if (!plays) {
      prepareSilence();
      begin();
      return;
    }
    let hasLeft = false;
    const isReady = Promise.all([
      slowness === 1 ? loadMusic() : prepareSilence(),
      new Promise((resolve) => setTimeout(resolve, ARRIVES_MS)),
    ]);
    void isReady.then(() => {
      if (!hasLeft) begin();
    });
    const timer = setTimeout(
      () => setIsOpen(true),
      (BEATS.land - at + PATIENCE_S) * 1000 * slowness,
    );
    return () => {
      hasLeft = true;
      clearTimeout(timer);
      fadeOutMusic();
    };
  }, [plays, at, slowness]);

  useEffect(() => {
    if (!isOpen || isCalm) return;
    setWaiting(isWaiting);
    actor.settleInto({
      state: "idle",
      mood: isWaiting ? "content" : undefined,
    });
    if (isWaiting) playTouch("next", 0, 0.3);
  }, [isOpen, isWaiting, isCalm, setWaiting, actor]);

  const tellLanded = useEffectEvent(() => onLanded?.());
  useEffect(() => {
    if (isOpen) tellLanded();
  }, [isOpen]);

  const onTouchStart = ({ nativeEvent }: GestureResponderEvent) => {
    if (isCalm) return;
    if (isOpen) opening.watch({ x: nativeEvent.pageX, y: nativeEvent.pageY });
    else opening.skip();
  };
  const { top } = opening;
  const windowStyle = useAnimatedStyle(() => ({
    transform: [{ translateY: top.get() }],
  }));
  const { box, column, ball } = layout;
  const isThere = !plays;
  const hasMusic = useHasMusic();
  const isOnPale = isOpen && page !== null && isPale(page);

  return (
    <View style={styles.room} onTouchStart={onTouchStart} testID="first-launch">
      {isSettled && isInFront && !isCalm ? (
        <TiltSensor onTilt={opening.tip} />
      ) : null}
      {isOnPale ? <StatusBar style="dark" /> : null}
      <Canvas pointerEvents="none" style={StyleSheet.absoluteFill}>
        <Picture picture={opening.picture} />
      </Canvas>
      <Animated.View
        pointerEvents={isOpen ? "box-none" : "none"}
        testID={isOpen ? "first-launch-open" : "first-launch-closed"}
        style={[
          styles.window,
          { left: (width - column) / 2, width: column },
          windowStyle,
        ]}
      >
        <WindowContent
          title={
            <MeltingTitle
              title={isOpen ? title : null}
              isThere={isThere}
              width={column - 2 * WINDOW_GUTTER}
              slowness={slowness}
            />
          }
          isOpen={isOpen}
          isThere={isThere}
          height={height - box.y}
          screenHeight={height}
          onHeight={setContent}
          onReach={settle}
        >
          {children}
        </WindowContent>
      </Animated.View>
      <LaunchGaia
        actor={actor}
        pose={opening.pose}
        eyes={opening.eyes}
        size={ball}
        isMoving={!isCalm}
        isSitting={isOpen}
        onHop={opening.hop}
      />
      {isOpen && corner ? (
        <View style={[styles.corner, styles.left, { top: insets.top }]}>
          {corner}
        </View>
      ) : null}
      {hasMusic ? (
        <View
          // Muting is not asking to be taken to the end.
          onTouchStart={(event) => event.stopPropagation()}
          style={[styles.corner, styles.right, { top: insets.top }]}
        >
          <MuteButton isOnPale={isOnPale} />
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  room: { flex: 1, backgroundColor: ROOM_COLOUR },
  window: { position: "absolute", top: 0 },
  corner: { position: "absolute", height: 34, justifyContent: "center" },
  left: { left: 22 },
  right: { right: 16 },
});
