import type { Gaze } from "@gaia/shared/mascot/act.types";
import type { MascotLook } from "@gaia/shared/mascot/options";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import type { View } from "react-native";
import { LogBox, StyleSheet } from "react-native";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import Animated, {
  measure,
  type SharedValue,
  useAnimatedRef,
  useAnimatedStyle,
  useFrameCallback,
  useReducedMotion,
  useSharedValue,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Mascot } from "@/features/mascot/components/Mascot";
import type { Place } from "@/features/mascot/place";
import type { FooterSpace } from "@/ui/FloatingFooter";
import { haptics } from "@/ui/haptics";
import { layout } from "@/ui/theme";
import { ARRIVED, type Drift, hasJumped, setOff, settle } from "./flight";
import { SLOT_SIZES, type Slot, type SlotName } from "./slots";

// A place that just left the screen is measured for a frame or two more, and has nothing to say.
LogBox.ignoreLogs([/LayoutMetrics/, /not a valid argument for measure/]);

/** Drawn as large as it ever gets here and scaled from there, so it is never drawn again. */
const DRAWN_PT = 152;
/** Where a finger on GAIA is a poke. In the header a tap opens the wardrobe, and by a line it scrolls. */
const POKEABLE: ReadonlySet<SlotName> = new Set([
  "hero",
  "writing",
  "steps",
  "ask",
]);
/** Beside a line that scrolls out under the header or the message box, it goes out over this many points. */
const EDGE = 24;
/** The rows of a thread at rest keep at least this far from both, and are seen in full there. */
const AT_REST = 12;
/** The screen before this one fades out over it, with its GAIA in the same place. */
const HANDOVER_MS = 240;

interface Room {
  top: SharedValue<number>;
  footer: FooterSpace;
}

/** How visible GAIA is beside a line of the thread: gone under the header and the message box. */
function visibility(place: Place, room: Room, height: number): number {
  "worklet";
  const { height: box, lift, rest } = room.footer;
  const half = place.size / 2;
  const above = place.y - half - room.top.get();
  const below = height - box.get() - lift.get() - rest - place.y - half;
  const nearest = Math.min(above, below) + AT_REST;
  return Math.max(0, Math.min(1, nearest / EDGE));
}

/** Keeps GAIA on its place every frame, also while that scrolls, and flies it over when the place changes. */
function useFlight(
  slot: Slot | undefined,
  from: Place | undefined,
  room: Room,
) {
  const root = useAnimatedRef<View>();
  const isCalm = useReducedMotion();
  const now = useSharedValue<Place | null>(from ?? null);
  const goal = useSharedValue<Place | null>(from ?? null);
  const drift = useSharedValue<Drift>(ARRIVED);
  const shown = useSharedValue(from ? 1 : 0);
  const waits = useSharedValue(from ? HANDOVER_MS : 0);
  const view = slot?.view;
  const size = slot ? SLOT_SIZES[slot.name] : 0;
  const scrolls = slot?.name === "work";

  useFrameCallback(({ timeSincePreviousFrame }) => {
    const elapsed = timeSincePreviousFrame ?? 0;
    if (waits.get() > 0) waits.set(waits.get() - elapsed);
    if (!view || waits.get() > 0) return;
    const stage = measure(root);
    const place = measure(view);
    if (!stage || !place) return;
    const next = {
      x: place.pageX - stage.pageX + place.width / 2,
      y: place.pageY - stage.pageY + place.height / 2,
      size,
    };
    const before = goal.get();
    let away = drift.get();
    const moved = before && (before.size !== size || hasJumped(before, next));
    if (before && moved && !isCalm) away = setOff(away, before, next);
    away = settle(away, elapsed);
    const at = {
      x: next.x + away.x,
      y: next.y + away.y,
      size: size + away.size,
    };
    goal.set(next);
    drift.set(away);
    now.set(at);
    const isLanded = Math.abs(away.x) + Math.abs(away.y) < EDGE;
    shown.set(scrolls && isLanded ? visibility(next, room, stage.height) : 1);
  });

  const style = useAnimatedStyle(() => {
    const at = now.get();
    return {
      opacity: at ? shown.get() : 0,
      transform: [
        { translateX: at?.x ?? 0 },
        { translateY: at?.y ?? 0 },
        { scale: (at?.size ?? DRAWN_PT) / DRAWN_PT },
      ],
    };
  });
  return { root, style };
}

interface ChatGaiaProps {
  look: MascotLook;
  activity: MascotActivity;
  /** Where it looks; left out, it glances around by itself. */
  gaze?: Gaze;
  /** Where it belongs now. */
  slot: Slot | undefined;
  /** Where it was on the screen before this one. */
  from?: Place;
  footer: FooterSpace;
  /** Not while another screen covers the chat. */
  isAlive: boolean;
  /** A finger stayed on it, where it can be touched. */
  onHold: () => void;
}

/** The chat's one GAIA: at the top, beside what it is doing, or leaning over the message box. */
export function ChatGaia({
  look,
  activity,
  gaze,
  slot,
  from,
  footer,
  isAlive,
  onHold,
}: ChatGaiaProps) {
  const top = useSharedValue(useSafeAreaInsets().top + layout.headerHeight);
  const { root, style } = useFlight(slot, from, { top, footer });
  const isPokeable = slot !== undefined && POKEABLE.has(slot.name);
  const held = Gesture.LongPress()
    .enabled(isPokeable)
    .runOnJS(true)
    .onStart(() => {
      haptics.medium();
      onHold();
    });
  return (
    <Animated.View
      ref={root}
      collapsable={false}
      pointerEvents="box-none"
      style={styles.stage}
    >
      <GestureDetector gesture={held}>
        <Animated.View
          pointerEvents={isPokeable ? "box-none" : "none"}
          style={[styles.gaia, style]}
        >
          <Mascot
            testID="chat-gaia"
            label="GAIA"
            look={look}
            size={DRAWN_PT}
            isAlive={isAlive}
            isTouchable={isPokeable}
            activity={activity}
            gaze={gaze}
          />
        </Animated.View>
      </GestureDetector>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  stage: { ...StyleSheet.absoluteFill, zIndex: 30 },
  gaia: {
    position: "absolute",
    left: -DRAWN_PT / 2,
    top: -DRAWN_PT / 2,
    width: DRAWN_PT,
    height: DRAWN_PT,
  },
});
