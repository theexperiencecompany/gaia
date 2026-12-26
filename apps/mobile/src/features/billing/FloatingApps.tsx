import { Image } from "expo-image";
import { useEffect } from "react";
import { StyleSheet, View } from "react-native";
import Animated, {
  Easing,
  useAnimatedStyle,
  useReducedMotion,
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

interface FloatingApp {
  name: string;
  source: number;
  /** Its middle: across from the middle of the screen, down from under the notch. */
  x: number;
  y: number;
  size: number;
  degrees: number;
  /** Further away is more blurred. */
  blur: number;
}

const APPS: readonly FloatingApp[] = [
  {
    name: "mail",
    source: require("../../../../web/public/images/icons/macos/mail.webp"),
    x: -137,
    y: 123,
    size: 54,
    degrees: -12,
    blur: 0,
  },
  {
    name: "calendar",
    source: require("../../../../web/public/images/icons/macos/calendar.webp"),
    x: 137,
    y: 117,
    size: 56,
    degrees: 11,
    blur: 0,
  },
  {
    name: "notion",
    source: require("../../../../web/public/images/icons/macos/notion.webp"),
    x: -97,
    y: 53,
    size: 36,
    degrees: 9,
    blur: 1.2,
  },
  {
    name: "slack",
    source: require("../../../../web/public/images/icons/macos/slack.webp"),
    x: 103,
    y: 49,
    size: 36,
    degrees: -10,
    blur: 1.2,
  },
  {
    name: "drive",
    source: require("../../../../web/public/images/icons/macos/drive.webp"),
    x: -161,
    y: 51,
    size: 26,
    degrees: 14,
    blur: 3,
  },
  {
    name: "figma",
    source: require("../../../../web/public/images/icons/macos/figma.webp"),
    x: 167,
    y: 45,
    size: 25,
    degrees: -15,
    blur: 3,
  },
  {
    name: "github",
    source: require("../../../../web/public/images/icons/macos/github.webp"),
    x: -107,
    y: 193,
    size: 38,
    degrees: -9,
    blur: 0.6,
  },
  {
    name: "telegram",
    source: require("../../../../web/public/images/icons/macos/telegram.webp"),
    x: 111,
    y: 191,
    size: 38,
    degrees: 10,
    blur: 0.6,
  },
  {
    name: "todoist",
    source: require("../../../../web/public/images/icons/macos/todoist.webp"),
    x: -171,
    y: 191,
    size: 28,
    degrees: 12,
    blur: 2.6,
  },
  {
    name: "whatsapp",
    source: require("../../../../web/public/images/icons/macos/whatsapp.webp"),
    x: 173,
    y: 191,
    size: 29,
    degrees: -13,
    blur: 2.6,
  },
];

const POP = { mass: 1, stiffness: 170, damping: 15 };
const POP_STAGGER_MS = 50;
const DRIFT = { points: 4.5, degrees: 2, ms: 5000 };

function Floater({ app, nth }: { app: FloatingApp; nth: number }) {
  const isStill = useReducedMotion();
  const size = useSharedValue(isStill ? 1 : 0.3);
  const shown = useSharedValue(isStill ? 1 : 0);
  const drift = useSharedValue(nth % 2 === 0 ? -1 : 1);
  useEffect(() => {
    if (isStill) return;
    const wait = nth * POP_STAGGER_MS;
    size.set(withDelay(wait, withSpring(1, POP)));
    shown.set(withDelay(wait, withTiming(1, { duration: 200 })));
    drift.set(
      withRepeat(
        withTiming(nth % 2 === 0 ? 1 : -1, {
          duration: DRIFT.ms + nth * 300,
          easing: Easing.inOut(Easing.sin),
        }),
        -1,
        true,
      ),
    );
  }, [isStill, nth, size, shown, drift]);
  const { degrees, blur } = app;
  const clarity = blur > 2 ? 0.55 : blur > 0 ? 0.85 : 1;
  const style = useAnimatedStyle(() => ({
    opacity: shown.get() * clarity,
    transform: [
      { translateY: drift.get() * DRIFT.points },
      { rotate: `${degrees + drift.get() * DRIFT.degrees}deg` },
      { scale: size.get() },
    ],
  }));
  return (
    <Animated.View style={style}>
      <Image
        source={app.source}
        blurRadius={blur}
        style={{ width: app.size, height: app.size }}
      />
    </Animated.View>
  );
}

/** The apps GAIA works in, adrift behind it. */
export function FloatingApps({ scale }: { scale: number }) {
  const { width } = useSafeAreaFrame();
  const { top } = useSafeAreaInsets();
  return (
    <View
      pointerEvents="none"
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      style={StyleSheet.absoluteFill}
    >
      {APPS.map((app, nth) => (
        <View
          key={app.name}
          style={{
            position: "absolute",
            left: width / 2 + app.x - app.size / 2,
            top: top + app.y * scale - app.size / 2,
          }}
        >
          <Floater app={app} nth={nth} />
        </View>
      ))}
    </View>
  );
}
