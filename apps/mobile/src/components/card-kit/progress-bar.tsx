import { View } from "react-native";
import { cn } from "@/lib/utils";

interface ProgressBarProps {
  value: number;
  color?: "default" | "accent" | "warning" | "success" | "danger";
  className?: string;
  "aria-label"?: string;
}

const PROGRESS_FILLS = {
  default: "bg-zinc-500",
  accent: "bg-accent",
  warning: "bg-warning",
  success: "bg-success",
  danger: "bg-danger",
} as const;

export function ProgressBar({
  value,
  color = "accent",
  className,
  "aria-label": label,
}: ProgressBarProps) {
  return (
    <View
      accessibilityRole="progressbar"
      accessibilityLabel={label}
      accessibilityValue={{ min: 0, max: 100, now: value }}
      className={cn(
        "h-2 w-full overflow-hidden rounded-full bg-zinc-700",
        className,
      )}
    >
      <View
        className={cn("h-full rounded-full", PROGRESS_FILLS[color])}
        style={{ width: `${value}%` }}
      />
    </View>
  );
}
