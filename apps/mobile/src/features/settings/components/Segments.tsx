import { Pressable, View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { cn } from "@/lib/utils";
import { haptics } from "@/ui/haptics";

interface SegmentsProps<Key extends string> {
  /** What is being chosen, for a screen reader. */
  label: string;
  options: readonly { key: Key; label: string }[];
  selected: Key;
  onSelect: (key: Key) => void;
  /** Shares out the full width instead of fitting its words. */
  isWide?: boolean;
}

/** A few ways to look at the same thing, side by side. */
export function Segments<Key extends string>({
  label,
  options,
  selected,
  onSelect,
  isWide = false,
}: SegmentsProps<Key>) {
  return (
    <View
      accessibilityRole="tablist"
      accessibilityLabel={label}
      className="flex-row rounded-full bg-tint p-0.5"
    >
      {options.map((option) => {
        const isSelected = option.key === selected;
        return (
          <Pressable
            key={option.key}
            accessibilityRole="tab"
            accessibilityState={{ selected: isSelected }}
            hitSlop={{ top: 8, bottom: 8 }}
            onPress={() => {
              if (isSelected) return;
              haptics.selection();
              onSelect(option.key);
            }}
            className={cn(
              "min-h-7 items-center justify-center rounded-full px-3 py-1",
              isWide && "flex-1",
              isSelected && "bg-control",
            )}
          >
            <Text
              className={cn(
                "text-sm font-medium",
                isSelected ? "text-ink" : "text-ink-muted",
              )}
            >
              {option.label}
            </Text>
          </Pressable>
        );
      })}
    </View>
  );
}
