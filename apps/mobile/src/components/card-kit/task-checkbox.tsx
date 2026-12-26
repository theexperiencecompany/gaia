import type { Priority } from "@gaia/shared/api/generated";
import { Pressable, View } from "react-native";
import { Tick02Icon } from "@/components/icons";
import { cn } from "@/lib/utils";

const PRIORITY_RINGS = {
  high: "border-danger",
  medium: "border-warning",
  low: "border-accent",
  none: "border-control-hover",
} as const satisfies Record<Priority, string>;

const TOUCH_MARGIN = 10;

interface TaskCheckboxProps {
  label: string;
  completed: boolean;
  priority: Priority;
  onChange: (completed: boolean) => void;
  size: "md" | "lg";
  className?: string;
}

/** A task's round control: a dashed ring in its priority colour until it is done. */
export function TaskCheckbox({
  label,
  completed,
  priority,
  onChange,
  size,
  className,
}: TaskCheckboxProps) {
  return (
    <Pressable
      accessibilityRole="checkbox"
      accessibilityLabel={label}
      accessibilityState={{ checked: completed }}
      hitSlop={TOUCH_MARGIN}
      onPress={() => onChange(!completed)}
      className={className}
    >
      <View
        className={cn(
          "items-center justify-center rounded-full",
          size === "lg" ? "size-6" : "size-5",
          completed
            ? "bg-accent"
            : cn("border-2 border-dashed", PRIORITY_RINGS[priority]),
        )}
      >
        {completed && (
          <Tick02Icon size={14} className="text-accent-foreground" />
        )}
      </View>
    </Pressable>
  );
}
