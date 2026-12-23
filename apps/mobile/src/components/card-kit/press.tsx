import { nativeClasses } from "@gaia/shared/cards/native-classes";
import { Pressable } from "react-native";
import { cn } from "@/lib/utils";
import { type BoxProps, withTextRuns } from "./elements";
import { InheritedTextStyle, useInheritedTextStyle } from "./text-style";

interface PressProps extends BoxProps {
  onPress?: () => void;
  disabled?: boolean;
  "aria-label"?: string;
  "aria-expanded"?: boolean;
}

export function Press({
  className,
  style,
  children,
  onPress,
  disabled,
  "aria-label": label,
  "aria-expanded": isExpanded,
}: PressProps) {
  const { box, text, lines } = nativeClasses(className);
  const inherited = cn(useInheritedTextStyle(), text);
  return (
    <InheritedTextStyle.Provider value={inherited}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={label}
        accessibilityState={{ expanded: isExpanded, disabled }}
        disabled={disabled}
        onPress={onPress}
        className={box}
        style={({ pressed }) => [style, pressed && { opacity: 0.7 }]}
      >
        {withTextRuns(children, lines)}
      </Pressable>
    </InheritedTextStyle.Provider>
  );
}

interface OptionToggleProps extends BoxProps {
  "aria-label": string;
  title: string;
  options: readonly [string, string];
  isSelected: boolean;
  onChange: (isSelected: boolean) => void;
}

/** Web puts the switch in a menu; with two options a tap says the same thing. */
export function OptionToggle({
  isSelected,
  onChange,
  ...props
}: OptionToggleProps) {
  return <Press {...props} onPress={() => onChange(!isSelected)} />;
}
