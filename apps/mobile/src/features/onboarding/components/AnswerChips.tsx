import { nativeClasses } from "@gaia/shared/cards/native-classes";
import { OPTION_STYLE } from "@gaia/shared/cards/option-style";
import type { OptionValue } from "@gaia/shared/onboarding/options.types";
import { useEffect, useState } from "react";
import {
  type LayoutRectangle,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import Animated, {
  FadeInDown,
  FadeOut,
  interpolate,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import { useResolveClassNames } from "uniwind";
import { InheritedTextStyle } from "@/components/card-kit/text-style";
import { SparklesIcon } from "@/components/icons";
import { cn } from "@/lib/utils";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";
import { SETTLE, useMotion } from "../motion";
import { ThreadRow } from "./ThreadRow";

const STAGGER_MS = 35;
/** A chosen answer takes this long to become the person's message. */
export const BECOMES_MESSAGE_MS = 340;
const LEAVES_MS = 180;

const PADDING_ABOVE = 12;
/** Where the message will be, from the top of the answers: UserBubble sits 8 under the question. */
const BUBBLE = { height: 40, top: 8 - PADDING_ABOVE };
const ICON = 16;
const ICON_GAP = 8;

export interface AnswerOption {
  value: OptionValue;
  label: string;
  /** Why it is offered to this person; marked with a sparkle. */
  note?: string;
}

type Fate = "stays" | "leaves" | "becomesMessage";

interface ChipProps {
  option: AnswerOption;
  role: "radio" | "checkbox";
  isPicked: boolean;
  blockedReason?: string;
  fate: Fate;
  rowWidth: number;
  index: number;
  onPress: () => void;
}

function Chip({
  option: { value, label, note },
  role,
  isPicked,
  blockedReason,
  fate,
  rowWidth,
  index,
  onPress,
}: ChipProps) {
  const { isStill, slowness } = useMotion();
  const { icon: Icon, tint } = OPTION_STYLE[value];
  const { box, text } = nativeClasses(isPicked ? tint.active : tint.idle);
  const { color } = useResolveClassNames(text);
  const [frame, setFrame] = useState<LayoutRectangle | null>(null);

  const gone = useSharedValue(0);
  useEffect(() => {
    if (fate === "stays") return;
    const ms = fate === "leaves" ? LEAVES_MS : BECOMES_MESSAGE_MS;
    gone.set(withTiming(1, { duration: ms * slowness, easing: SETTLE }));
  }, [fate, gone, slowness]);

  const isMoving = fate === "becomesMessage" && frame !== null;
  const byX = isMoving ? rowWidth - frame.width - frame.x : 0;
  const byY = isMoving
    ? BUBBLE.top + BUBBLE.height / 2 - frame.height / 2 - frame.y
    : 0;
  const place = useAnimatedStyle(() => ({
    opacity: fate === "leaves" ? 1 - gone.get() : 1,
    transform: [
      { translateX: gone.get() * byX },
      { translateY: gone.get() * byY },
      { scale: fate === "leaves" ? 1 - gone.get() * 0.04 : 1 },
    ],
  }));
  // The blue grows over the chip while the room for its icon closes.
  const message = useAnimatedStyle(() => ({
    opacity: interpolate(gone.get(), [0, 0.6], [0, 1], "clamp"),
    left: gone.get() * (ICON + ICON_GAP),
  }));

  const chip = useAnimatedStyle(() => ({
    opacity:
      fate === "becomesMessage"
        ? interpolate(gone.get(), [0.5, 1], [1, 0], "clamp")
        : 1,
  }));

  return (
    <Animated.View
      onLayout={({ nativeEvent }) => setFrame(nativeEvent.layout)}
      style={[styles.cell, { zIndex: fate === "becomesMessage" ? 1 : 0 }]}
      entering={
        isStill
          ? undefined
          : FadeInDown.delay(index * STAGGER_MS * slowness).duration(
              300 * slowness,
            )
      }
      exiting={isStill ? undefined : FadeOut.duration(LEAVES_MS * slowness)}
    >
      <Animated.View style={place}>
        <InheritedTextStyle.Provider value={text}>
          <Animated.View style={chip}>
            <Pressable
              testID={`option-${value}`}
              accessibilityRole={role}
              accessibilityLabel={label}
              accessibilityHint={blockedReason ?? note}
              accessibilityState={{
                checked: isPicked,
                disabled: !!blockedReason,
              }}
              disabled={!!blockedReason || fate !== "stays"}
              onPress={onPress}
              className={cn(
                "min-h-11 flex-row items-center rounded-full px-4 py-2",
                box,
                blockedReason && "opacity-40",
              )}
              style={({ pressed }) => [
                styles.chip,
                pressed && { transform: [{ scale: 0.97 }] },
              ]}
            >
              <Icon className="size-4" />
              <Text style={[styles.label, { color }]}>{label}</Text>
              {note ? <SparklesIcon className="size-3.5" /> : null}
            </Pressable>
          </Animated.View>
          {fate === "becomesMessage" ? (
            <Animated.View style={[styles.message, message]}>
              <Text style={[styles.label, styles.messageText]}>{label}</Text>
            </Animated.View>
          ) : null}
        </InheritedTextStyle.Provider>
      </Animated.View>
    </Animated.View>
  );
}

interface AnswerChipsProps {
  label: string;
  options: readonly AnswerOption[];
  isMultiple?: boolean;
  picked: ReadonlySet<string>;
  /** Why no more can be picked; the rest are dimmed. */
  blockedReason?: string;
  /** The answer on its way to becoming the person's message. */
  chosen?: string | null;
  /** All of them are on their way out. */
  areLeaving?: boolean;
  onPick: (value: OptionValue) => void;
}

/** The person's side of a question: every answer, one tap away. */
export function AnswerChips({
  label,
  options,
  isMultiple = false,
  picked,
  blockedReason,
  chosen = null,
  areLeaving = false,
  onPick,
}: AnswerChipsProps) {
  const [rowWidth, setRowWidth] = useState(0);
  const fateOf = (value: string): Fate => {
    if (value === chosen) return "becomesMessage";
    return chosen !== null || areLeaving ? "leaves" : "stays";
  };
  if (options.length === 0) return null;
  return (
    <ThreadRow isBubble={false}>
      <View style={styles.side}>
        <View
          accessibilityLabel={label}
          accessibilityRole={isMultiple ? undefined : "radiogroup"}
          onLayout={({ nativeEvent }) => setRowWidth(nativeEvent.layout.width)}
          style={styles.answers}
        >
          {options.map((option, index) => (
            <Chip
              key={option.value}
              index={index}
              option={option}
              role={isMultiple ? "checkbox" : "radio"}
              isPicked={picked.has(option.value)}
              blockedReason={
                picked.has(option.value) ? undefined : blockedReason
              }
              fate={fateOf(option.value)}
              rowWidth={rowWidth}
              onPress={() => {
                haptics.selection();
                onPick(option.value);
              }}
            />
          ))}
        </View>
      </View>
    </ThreadRow>
  );
}

const styles = StyleSheet.create({
  side: { paddingHorizontal: 16, paddingTop: PADDING_ABOVE },
  answers: {
    flexDirection: "row",
    flexWrap: "wrap",
    justifyContent: "flex-end",
    gap: 10,
  },
  cell: { maxWidth: "100%" },
  chip: { gap: ICON_GAP },
  label: {
    flexShrink: 1,
    fontFamily: fonts.medium,
    fontSize: 16,
    lineHeight: 24,
  },
  message: {
    position: "absolute",
    top: 0,
    right: 0,
    bottom: 0,
    alignItems: "flex-end",
    justifyContent: "center",
    paddingHorizontal: 16,
    borderRadius: 22,
    backgroundColor: colors.accent,
  },
  messageText: { color: "#000000", fontFamily: fonts.regular },
});
