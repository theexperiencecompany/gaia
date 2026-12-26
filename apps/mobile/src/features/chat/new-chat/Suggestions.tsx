import type { Suggestion } from "@gaia/shared/mascot/moments";
import {
  changeLine,
  dealFrom,
  turnPage,
} from "@gaia/shared/mascot/suggestionDeck";
import { use, useEffect, useState } from "react";
import { Pressable, Text } from "react-native";
import { DrawerGestureContext } from "react-native-drawer-layout";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import Animated, {
  FadeInDown,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { STARTER_ICONS } from "./starter-icons";

/** One line quietly becomes another this often, while nobody touches or types. */
const CHANGE_MS = 7000;
const SPRING = { mass: 1, stiffness: 260, damping: 30 };
/** The lines give way to a finger, but less than it moves. */
const GIVE = 0.6;
const FAR_ENOUGH = 45;
const FAST_ENOUGH = 500;
/** The next three come in from this far beside. */
const COMES_FROM = 70;
/** Moved this far, the lines have all but gone. */
const GONE = 220;

interface SuggestionsProps {
  all: readonly Suggestion[];
  /** Nobody is writing or looking elsewhere. */
  isQuiet: boolean;
  onPick: (prompt: string) => void;
}

/** Things to ask for, three at a time: swipe for others, or leave them and one changes now and then. */
export function Suggestions({ all, isQuiet, onPick }: SuggestionsProps) {
  const styles = useStyles();
  const colors = useColors();
  const isStill = useReducedMotion();
  const [deck, setDeck] = useState(() => dealFrom(all));
  const [isTouched, setIsTouched] = useState(false);
  /** How many lines changed by themselves. */
  const [changes, setChanges] = useState(0);
  const moved = useSharedValue(0);

  const changesByItself = isQuiet && !isTouched && !isStill;
  // Counted again from every change and every touch, so a line never goes just as it is reached for.
  useEffect(() => {
    if (!changesByItself) return;
    const timer = setTimeout(() => {
      setDeck((now) => changeLine(now, changes % now.shown.length));
      setChanges((now) => now + 1);
    }, CHANGE_MS);
    return () => clearTimeout(timer);
  }, [changesByItself, changes]);

  const turn = (isBack: boolean) => {
    haptics.selection();
    setDeck((now) => turnPage(now, isBack));
    moved.set(isBack ? -COMES_FROM : COMES_FROM);
    moved.set(withSpring(0, SPRING));
  };
  const drawer = use(DrawerGestureContext);
  const swipe = Gesture.Pan()
    .activeOffsetX([-12, 12])
    .failOffsetY([-12, 12])
    .runOnJS(true)
    .onBegin(() => setIsTouched(true))
    .onUpdate(({ translationX }) => moved.set(translationX * GIVE))
    .onEnd(({ translationX, velocityX }) => {
      const isMeant =
        Math.abs(translationX) > FAR_ENOUGH ||
        Math.abs(velocityX) > FAST_ENOUGH;
      if (isMeant) turn(translationX > 0);
      else moved.set(withSpring(0, SPRING));
    })
    .onFinalize(() => setIsTouched(false));
  // Anywhere else a swipe to the right opens the chats.
  if (drawer) swipe.blocksExternalGesture(drawer);

  const style = useAnimatedStyle(() => ({
    opacity: Math.max(0.3, 1 - Math.abs(moved.get()) / GONE),
    transform: [{ translateX: moved.get() }],
  }));
  return (
    <GestureDetector gesture={swipe}>
      <Animated.View testID="suggestions" style={[styles.lines, style]}>
        {deck.shown.map(({ prompt, icon }, index) => {
          const Icon = STARTER_ICONS[icon];
          return (
            <Animated.View
              key={prompt}
              entering={changes > 0 && !isStill ? FadeInDown : undefined}
            >
              <Pressable
                testID={`suggestion-${index}`}
                accessibilityRole="button"
                onPress={() => {
                  haptics.selection();
                  onPick(prompt);
                }}
                style={({ pressed }) => [
                  styles.line,
                  pressed && styles.pressed,
                ]}
              >
                <Icon size={20} color={colors.textMuted} />
                <Text style={styles.words} numberOfLines={2}>
                  {prompt}
                </Text>
              </Pressable>
            </Animated.View>
          );
        })}
      </Animated.View>
    </GestureDetector>
  );
}

const useStyles = themedStyles((colors) => ({
  lines: { paddingHorizontal: 24 },
  line: {
    flexDirection: "row",
    alignItems: "center",
    gap: 14,
    minHeight: 47,
    paddingVertical: 6,
  },
  pressed: { opacity: 0.6 },
  words: {
    flex: 1,
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 15.5,
    lineHeight: 21,
  },
}));
