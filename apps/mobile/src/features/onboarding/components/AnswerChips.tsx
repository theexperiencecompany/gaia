import { nativeClasses } from "@gaia/shared/cards/native-classes";
import { OPTION_STYLE, type OptionHue } from "@gaia/shared/cards/option-style";
import type { OptionValue } from "@gaia/shared/onboarding/options.types";
import { useRef } from "react";
import {
  type LayoutRectangle,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import Animated, { LayoutAnimationConfig } from "react-native-reanimated";
import { useResolveClassNames } from "uniwind";
import { InheritedTextStyle } from "@/components/card-kit/text-style";
import { SparklesIcon } from "@/components/icons";
import { cn } from "@/lib/utils";
import { haptics } from "@/ui/haptics";
import { fonts } from "@/ui/theme";
import { appears, fadesOut, reshapes, useMotion } from "../motion";
import { useCue } from "../rehearsal";
import type { Takeoff } from "./AnswerBubble";
import { ThreadRow } from "./ThreadRow";

const PADDING_ABOVE = 12;
/** Where the message will be, from the top of the answers: UserBubble sits 8 under the question. */
const BUBBLE = { height: 40, top: 8 - PADDING_ABOVE };

/** The strong colour under white words: the resting look, soft with deep words, is the web's too. */
export const PICKED: Record<OptionHue, string> = {
  red: "bg-picked-red text-on-dark",
  orange: "bg-picked-orange text-on-dark",
  yellow: "bg-picked-yellow text-on-dark",
  green: "bg-picked-green text-on-dark",
  teal: "bg-picked-teal text-on-dark",
  blue: "bg-picked-blue text-on-dark",
  indigo: "bg-picked-indigo text-on-dark",
  violet: "bg-picked-violet text-on-dark",
  fuchsia: "bg-picked-fuchsia text-on-dark",
  pink: "bg-picked-pink text-on-dark",
};

export interface AnswerOption {
  value: OptionValue;
  label: string;
  /** Why it is offered to this person; marked with a sparkle. */
  note?: string;
}

interface ChipProps {
  option: AnswerOption;
  role: "radio" | "checkbox";
  isPicked: boolean;
  blockedReason?: string;
  /** Goes without fading: the answers come back as one, over where it was. */
  goesAtOnce: boolean;
  onFrame: (frame: LayoutRectangle) => void;
  onPress: () => void;
}

function Chip({
  option: { value, label, note },
  role,
  isPicked,
  blockedReason,
  goesAtOnce,
  onFrame,
  onPress,
}: ChipProps) {
  const motion = useMotion();
  const { icon: Icon, tint } = OPTION_STYLE[value];
  const { box, text } = nativeClasses(isPicked ? PICKED[tint.hue] : tint.idle);
  const { color } = useResolveClassNames(text);
  return (
    <Animated.View
      onLayout={({ nativeEvent }) => onFrame(nativeEvent.layout)}
      style={styles.cell}
      entering={appears(motion)}
      exiting={goesAtOnce ? undefined : fadesOut(motion)}
      layout={reshapes(motion)}
    >
      <InheritedTextStyle.Provider value={text}>
        <Pressable
          testID={`option-${value}`}
          accessibilityRole={role}
          accessibilityLabel={label}
          accessibilityHint={blockedReason ?? note}
          accessibilityState={{ checked: isPicked, disabled: !!blockedReason }}
          disabled={!!blockedReason}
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
      </InheritedTextStyle.Provider>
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
  /** Only what is picked is here, beside the message box. */
  isAside?: boolean;
  /** `from` is how far the answer was from the place its message takes. */
  onPick: (value: string, from?: Takeoff) => void;
}

/** The person's side of a question: every answer, one tap away. */
export function AnswerChips({
  label,
  options,
  isMultiple = false,
  picked,
  blockedReason,
  isAside = false,
  onPick,
}: AnswerChipsProps) {
  const motion = useMotion();
  const rowWidth = useRef(0);
  const frames = useRef(new Map<string, LayoutRectangle>());
  const pick = (value: string) => {
    const frame = frames.current.get(value);
    onPick(
      value,
      frame && {
        x: frame.x + frame.width - rowWidth.current,
        y: frame.y + frame.height / 2 - (BUBBLE.top + BUBBLE.height / 2),
      },
    );
  };
  useCue("pick", pick);
  if (options.length === 0) return null;
  return (
    <ThreadRow canStart={false}>
      <Animated.View style={styles.side} entering={appears(motion)}>
        <View
          accessibilityLabel={label}
          accessibilityRole={isMultiple ? undefined : "radiogroup"}
          onLayout={({ nativeEvent }) => {
            rowWidth.current = nativeEvent.layout.width;
          }}
          style={styles.answers}
        >
          {/* They arrive as one; later each comes and goes by itself. */}
          <LayoutAnimationConfig skipEntering>
            {options.map((option) => (
              <Chip
                key={option.value}
                option={option}
                role={isMultiple ? "checkbox" : "radio"}
                isPicked={picked.has(option.value)}
                blockedReason={
                  picked.has(option.value) ? undefined : blockedReason
                }
                goesAtOnce={isAside}
                onFrame={(frame) => frames.current.set(option.value, frame)}
                onPress={() => {
                  haptics.selection();
                  pick(option.value);
                }}
              />
            ))}
          </LayoutAnimationConfig>
        </View>
      </Animated.View>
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
  chip: { gap: 8 },
  label: {
    flexShrink: 1,
    fontFamily: fonts.medium,
    fontSize: 16,
    lineHeight: 24,
  },
});
