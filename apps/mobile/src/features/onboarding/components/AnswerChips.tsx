import { nativeClasses } from "@gaia/shared/cards/native-classes";
import { OPTION_STYLE, type OptionHue } from "@gaia/shared/cards/option-style";
import type { OptionValue } from "@gaia/shared/onboarding/options.types";
import {
  type GestureResponderEvent,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import Animated from "react-native-reanimated";
import { useResolveClassNames } from "uniwind";
import { InheritedTextStyle } from "@/components/card-kit/text-style";
import { SparklesIcon } from "@/components/icons";
import { cn } from "@/lib/utils";
import { haptics } from "@/ui/haptics";
import { fonts } from "@/ui/theme";
import { arrives, fadesOut, reshapes, useMotion } from "../motion";
import { useCue } from "../rehearsal";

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

/** Where they touched; absent when a preview or a screen reader did it. */
export type Touch = Pick<
  GestureResponderEvent["nativeEvent"],
  "pageX" | "pageY"
>;

interface ChipProps {
  option: AnswerOption;
  nth: number;
  role: "radio" | "checkbox";
  isPicked: boolean;
  /** Why it cannot be picked now. It still takes the tap, so GAIA can say so. */
  blockedReason?: string;
  onPress: (touch: Touch) => void;
}

function Chip({
  option: { value, label, note },
  nth,
  role,
  isPicked,
  blockedReason,
  onPress,
}: ChipProps) {
  const motion = useMotion();
  const { icon: Icon, tint } = OPTION_STYLE[value];
  const { box, text } = nativeClasses(isPicked ? PICKED[tint.hue] : tint.idle);
  const { color } = useResolveClassNames(text);
  return (
    <Animated.View
      style={styles.cell}
      entering={arrives(motion, nth)}
      exiting={fadesOut(motion)}
      layout={reshapes(motion)}
    >
      <InheritedTextStyle.Provider value={text}>
        <Pressable
          testID={`option-${value}`}
          accessibilityRole={role}
          accessibilityLabel={label}
          accessibilityHint={blockedReason ?? note}
          accessibilityState={{ checked: isPicked, disabled: !!blockedReason }}
          onPress={({ nativeEvent }) => onPress(nativeEvent)}
          className={cn(
            "min-h-11 flex-row items-center rounded-full px-4 py-2",
            box,
            blockedReason && "opacity-40",
          )}
          style={({ pressed }) => [
            styles.chip,
            isPicked && styles.picked,
            pressed && styles.pressed,
          ]}
        >
          <Icon className="size-[18px]" />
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
  onPick: (value: string, touch?: Touch) => void;
}

/** Every answer to a question, one tap away. */
export function AnswerChips({
  label,
  options,
  isMultiple = false,
  picked,
  blockedReason,
  onPick,
}: AnswerChipsProps) {
  useCue("pick", onPick);
  return (
    <View
      accessibilityLabel={label}
      accessibilityRole={isMultiple ? undefined : "radiogroup"}
      style={styles.answers}
    >
      {options.map((option, nth) => (
        <Chip
          key={option.value}
          option={option}
          nth={nth}
          role={isMultiple ? "checkbox" : "radio"}
          isPicked={picked.has(option.value)}
          blockedReason={picked.has(option.value) ? undefined : blockedReason}
          onPress={(touch) => {
            haptics.selection();
            onPick(option.value, touch);
          }}
        />
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  answers: {
    flexDirection: "row",
    flexWrap: "wrap",
    justifyContent: "center",
    gap: 8,
  },
  cell: { maxWidth: "100%" },
  chip: { gap: 8 },
  picked: { transform: [{ scale: 1.045 }] },
  pressed: { transform: [{ scale: 0.95 }] },
  label: {
    flexShrink: 1,
    fontFamily: fonts.semibold,
    fontSize: 15,
    lineHeight: 22,
  },
});
