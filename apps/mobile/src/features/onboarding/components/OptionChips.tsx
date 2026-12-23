import { nativeClasses } from "@gaia/shared/cards/native-classes";
import { OPTION_STYLE } from "@gaia/shared/cards/option-style";
import type { OptionValue } from "@gaia/shared/onboarding/options.types";
import { Pressable, View } from "react-native";
import Animated, {
  FadeInDown,
  useReducedMotion,
} from "react-native-reanimated";
import { Text } from "@/components/card-kit/elements";
import { InheritedTextStyle } from "@/components/card-kit/text-style";
import { SparklesIcon } from "@/components/icons";
import { cn } from "@/lib/utils";
import { haptics } from "@/ui/haptics";

const STAGGER_MS = 35;

interface Option {
  value: OptionValue;
  label: string;
}

interface ChipProps {
  option: Option;
  role: "radio" | "checkbox";
  isPicked: boolean;
  /** Why it cannot be picked now; said aloud, and shown by dimming it. */
  blockedReason?: string;
  /** Why it is offered to this person; marked with a sparkle. */
  note?: string;
  onPress: () => void;
}

function OptionChip({
  option: { value, label },
  role,
  isPicked,
  blockedReason,
  note,
  onPress,
}: ChipProps) {
  const { icon: Icon, tint } = OPTION_STYLE[value];
  const { box, text } = nativeClasses(isPicked ? tint.active : tint.idle);
  return (
    <InheritedTextStyle.Provider value={text}>
      <Pressable
        testID={`option-${value}`}
        accessibilityRole={role}
        accessibilityLabel={label}
        accessibilityHint={blockedReason ?? note}
        accessibilityState={{ checked: isPicked, disabled: !!blockedReason }}
        disabled={!!blockedReason}
        onPress={() => {
          haptics.selection();
          onPress();
        }}
        className={cn(
          "min-h-11 flex-row items-center gap-2 rounded-full px-4 py-2",
          box,
          blockedReason && "opacity-50",
        )}
        style={({ pressed }) => pressed && { transform: [{ scale: 0.96 }] }}
      >
        <Icon className="size-4" />
        <Text className="shrink font-medium text-[15px]">{label}</Text>
        {note ? <SparklesIcon className="size-3.5" /> : null}
      </Pressable>
    </InheritedTextStyle.Provider>
  );
}

interface OptionChipsProps {
  label: string;
  options: readonly Option[];
  isMultiple?: boolean;
  isPicked: (value: OptionValue) => boolean;
  blockedReason?: string;
  noteFor?: (value: OptionValue) => string | undefined;
  onPick: (value: OptionValue) => void;
}

/** The answers to a question, each with its own colour and icon, as on the web. */
export function OptionChips({
  label,
  options,
  isMultiple = false,
  isPicked,
  blockedReason,
  noteFor,
  onPick,
}: OptionChipsProps) {
  const isStill = useReducedMotion();
  return (
    <View
      accessibilityLabel={label}
      accessibilityRole={isMultiple ? undefined : "radiogroup"}
      className="flex-row flex-wrap justify-end gap-2.5"
    >
      {options.map((option, index) => (
        <Animated.View
          key={option.value}
          entering={
            isStill
              ? undefined
              : FadeInDown.delay(index * STAGGER_MS).duration(300)
          }
        >
          <OptionChip
            option={option}
            role={isMultiple ? "checkbox" : "radio"}
            isPicked={isPicked(option.value)}
            blockedReason={isPicked(option.value) ? undefined : blockedReason}
            note={noteFor?.(option.value)}
            onPress={() => onPick(option.value)}
          />
        </Animated.View>
      ))}
    </View>
  );
}
