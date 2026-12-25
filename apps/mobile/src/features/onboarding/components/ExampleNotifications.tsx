import { Image } from "expo-image";
import {
  useContext,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useState,
} from "react";
import { Text, View } from "react-native";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  withSpring,
  withTiming,
} from "react-native-reanimated";
import { fonts, themedStyles } from "@/ui/theme";
import { useMotion } from "../motion";
import { RehearsalContext } from "../rehearsal";

const CARD_HEIGHT = 76;
/** Fanned open, one under the other. */
const OPEN_STEP = 84;
/** Tucked, each a little lower and smaller than the one before. */
const TUCKED = { step: 11, shrink: 0.055 };
/** Where one comes from. */
const ARRIVES_FROM = -96;
const SHOWN = 3;
/** Bouncier than anything that travels: it lands. */
const LANDS = { mass: 1, stiffness: 190, damping: 20 };
const AGES = ["now", "20m", "1h", "3h"] as const;

/** One round: three arrive, they open for a look, and close again. */
const ROUND: readonly { waitMs: number; does: "arrive" | "open" | "close" }[] =
  [
    { waitMs: 200, does: "arrive" },
    { waitMs: 1250, does: "arrive" },
    { waitMs: 1250, does: "arrive" },
    { waitMs: 1400, does: "open" },
    { waitMs: 3300, does: "close" },
    { waitMs: 500, does: "close" },
  ];

interface CardProps {
  name: string;
  text: string;
  /** Counted from the newest. */
  place: number;
  isOpen: boolean;
}

function Card({ name, text, place, isOpen }: CardProps) {
  const { isStill } = useMotion();
  const styles = useStyles();
  const isShown = place < SHOWN;
  const y = isOpen ? place * OPEN_STEP : place * TUCKED.step;
  const scale = isOpen ? 1 : 1 - place * TUCKED.shrink;
  const isReadable = isOpen || place === 0;

  const top = useSharedValue(isStill ? y : ARRIVES_FROM);
  const size = useSharedValue(isStill ? scale : 0.96);
  const shown = useSharedValue(isStill && isShown ? 1 : 0);
  const words = useSharedValue(1);
  useLayoutEffect(() => {
    top.set(isStill ? y : withSpring(y, LANDS));
    size.set(isStill ? scale : withSpring(scale, LANDS));
    shown.set(withTiming(isShown ? 1 : 0, { duration: 250 }));
    words.set(withTiming(isReadable ? 1 : 0, { duration: 220 }));
  }, [top, size, shown, words, y, scale, isShown, isReadable, isStill]);
  const card = useAnimatedStyle(() => ({
    opacity: shown.get(),
    transform: [{ translateY: top.get() }, { scale: size.get() }],
  }));
  const inside = useAnimatedStyle(() => ({ opacity: words.get() }));

  return (
    <Animated.View style={[styles.card, { zIndex: SHOWN + 1 - place }, card]}>
      <Animated.View style={[styles.inside, inside]}>
        <Image
          source={require("@/assets/icons/app-icon.webp")}
          style={styles.icon}
        />
        <View style={styles.words}>
          <Text style={styles.name} numberOfLines={1}>
            {name}
          </Text>
          <Text style={styles.text} numberOfLines={2}>
            {text}
          </Text>
        </View>
        <Text style={styles.age}>{AGES[place] ?? ""}</Text>
      </Animated.View>
    </Animated.View>
  );
}

interface ExampleNotificationsProps {
  /** What this person calls their GAIA: iOS writes who it is from. */
  name: string;
  examples: readonly string[];
  /** One landed. */
  onArrive: () => void;
}

/** Notifications GAIA could send, landing on each other and opening up, as iOS stacks them. */
export function ExampleNotifications({
  name,
  examples,
  onArrive,
}: ExampleNotificationsProps) {
  const { isStill } = useMotion();
  const { slowness } = useContext(RehearsalContext);
  const styles = useStyles();
  const [arrived, setArrived] = useState(0);
  const [isOpen, setIsOpen] = useState(false);
  const land = useEffectEvent(() => {
    setArrived((count) => count + 1);
    onArrive();
  });

  useEffect(() => {
    if (isStill) return;
    let timer: ReturnType<typeof setTimeout>;
    const play = (at: number) => {
      const { waitMs, does } = ROUND[at % ROUND.length] ?? ROUND[0];
      timer = setTimeout(() => {
        if (does === "arrive") land();
        else setIsOpen(does === "open");
        play(at + 1);
      }, waitMs * slowness);
    };
    play(0);
    return () => clearTimeout(timer);
  }, [isStill, slowness]);

  // One more than is shown, so the last fades out under the others instead of vanishing.
  const newest = isStill ? SHOWN : arrived;
  const cards = Array.from(
    { length: Math.min(newest, SHOWN + 1) },
    (_, place) => ({ place, nth: newest - 1 - place }),
  );
  return (
    <View
      accessible
      accessibilityRole="image"
      accessibilityLabel={`Examples of what I could send you: ${examples.slice(0, SHOWN).join(" ")}`}
      style={styles.stack}
    >
      {cards.map(({ place, nth }) => (
        <Card
          key={nth}
          name={name}
          text={examples[nth % examples.length] ?? ""}
          place={place}
          isOpen={isStill || isOpen}
        />
      ))}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  stack: { height: OPEN_STEP * SHOWN },
  card: {
    position: "absolute",
    left: 2,
    right: 2,
    height: CARD_HEIGHT,
    borderRadius: 22,
    borderCurve: "continuous",
    backgroundColor: colors.control,
    borderWidth: 1,
    borderColor: colors.hairline,
    transformOrigin: "top",
  },
  inside: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    gap: 11,
    paddingHorizontal: 14,
  },
  icon: { width: 40, height: 40, borderRadius: 10 },
  words: { flex: 1 },
  name: { color: colors.text, fontFamily: fonts.semibold, fontSize: 15 },
  text: {
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 15,
    lineHeight: 19,
  },
  age: {
    alignSelf: "flex-start",
    marginTop: 12,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
}));
