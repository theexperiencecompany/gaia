import type { MascotLook } from "@gaia/shared/mascot/options";
import { OUTFITS } from "@gaia/shared/mascot/options";
import { useEffect } from "react";
import { StyleSheet, View } from "react-native";
import Animated, {
  Easing,
  useAnimatedStyle,
  useSharedValue,
  withDelay,
  withRepeat,
  withSpring,
  withTiming,
} from "react-native-reanimated";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { MainButton } from "@/ui/MainButton";
import { useMotion } from "../motion";
import { WORDS } from "../words";
import { QuietButton } from "./QuietButton";
import { StepFrame } from "./StepFrame";

const outfit = (label: string): MascotLook => {
  const found = OUTFITS.find((each) => each.label === label);
  if (!found) throw new Error(`There is no outfit called ${label}`);
  const { label: _label, ...worn } = found;
  return { ...worn, eye_style: "smooth" };
};
const plain = (skin: MascotLook["skin"]): MascotLook => ({
  skin,
  eye_style: "smooth",
});

interface Neighbour {
  look: MascotLook;
  /** Its middle: across from the middle of the screen, down from under the notch, as drawn. */
  x: number;
  y: number;
  size: number;
  degrees: number;
}

const NEIGHBOURS: readonly Neighbour[] = [
  { look: outfit("Cosy"), x: -129, y: 109, size: 60, degrees: -14 },
  { look: plain("sunshine"), x: -1, y: 91, size: 50, degrees: 10 },
  { look: outfit("Night drive"), x: 127, y: 109, size: 60, degrees: 13 },
  { look: plain("mint"), x: -157, y: 231, size: 50, degrees: 14 },
  { look: plain("nebula"), x: 157, y: 237, size: 52, degrees: -12 },
  { look: outfit("Cat person"), x: -137, y: 353, size: 60, degrees: 9 },
  { look: outfit("Space walk"), x: 139, y: 365, size: 58, degrees: -9 },
  { look: plain("rose"), x: -53, y: 427, size: 52, degrees: -13 },
  { look: outfit("Festival"), x: 51, y: 437, size: 56, degrees: 11 },
];

const POP = { mass: 1, stiffness: 170, damping: 14 };
const POP_STAGGER_MS = 45;
/** How far one drifts to either side of its place, and how slowly. */
const DRIFT = { points: 5, degrees: 3, ms: 5000, unevenMs: 700 };

function Drifter({ neighbour, nth }: { neighbour: Neighbour; nth: number }) {
  const { isStill } = useMotion();
  const size = useSharedValue(isStill ? 1 : 0.3);
  const shown = useSharedValue(isStill ? 1 : 0);
  const drift = useSharedValue(nth % 2 === 0 ? -1 : 1);
  useEffect(() => {
    if (isStill) return;
    const wait = nth * POP_STAGGER_MS;
    size.set(withDelay(wait, withSpring(1, POP)));
    shown.set(withDelay(wait, withTiming(1, { duration: 180 })));
    const from = nth % 2 === 0 ? -1 : 1;
    drift.set(
      withRepeat(
        withTiming(-from, {
          duration: DRIFT.ms + (nth % 4) * DRIFT.unevenMs,
          easing: Easing.inOut(Easing.sin),
        }),
        -1,
        true,
      ),
    );
  }, [isStill, nth, size, shown, drift]);
  const { degrees } = neighbour;
  const style = useAnimatedStyle(() => ({
    opacity: shown.get(),
    transform: [
      { translateY: drift.get() * DRIFT.points },
      { rotate: `${degrees + drift.get() * DRIFT.degrees}deg` },
      { scale: size.get() },
    ],
  }));
  return (
    <Animated.View style={style}>
      <MascotStill look={neighbour.look} size={neighbour.size} />
    </Animated.View>
  );
}

interface CustomiseStepProps {
  titleTop: number;
  scale: number;
  onCustomise: () => void;
  onKeep: () => void;
}

/** GAIA among others of its kind, only to look at; its own wardrobe is one tap away, and never forced. */
export function CustomiseStep({
  titleTop,
  scale,
  onCustomise,
  onKeep,
}: CustomiseStepProps) {
  const { width } = useSafeAreaFrame();
  const { top } = useSafeAreaInsets();
  return (
    <>
      <View
        pointerEvents="none"
        accessibilityElementsHidden
        importantForAccessibility="no-hide-descendants"
        style={StyleSheet.absoluteFill}
      >
        {NEIGHBOURS.map((neighbour, nth) => (
          <View
            key={`${neighbour.x} ${neighbour.y}`}
            style={[
              styles.neighbour,
              {
                left: width / 2 + neighbour.x - neighbour.size / 2,
                top: top + neighbour.y * scale - neighbour.size / 2,
              },
            ]}
          >
            <Drifter neighbour={neighbour} nth={nth} />
          </View>
        ))}
      </View>
      <StepFrame
        titleTop={titleTop}
        title={WORDS.customise.title}
        line={WORDS.customise.line}
        footer={
          <>
            <MainButton
              testID="onboarding-customise"
              label={WORDS.customise.go}
              onPress={onCustomise}
            />
            <QuietButton
              testID="onboarding-keep-default"
              label={WORDS.customise.keep}
              onPress={onKeep}
            />
          </>
        }
      />
    </>
  );
}

const styles = StyleSheet.create({ neighbour: { position: "absolute" } });
