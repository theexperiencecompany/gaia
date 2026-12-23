import { ActivityIndicator, View } from "react-native";
import { useResolveClassNames } from "uniwind";
import { cn } from "@/lib/utils";
import { useInheritedTextStyle } from "./text-style";

export function Skeleton({ className }: { className?: string }) {
  return <View className={cn("animate-pulse bg-zinc-700/50", className)} />;
}

interface SpinnerProps {
  size?: "sm" | "md";
  color?: "current" | "accent";
}

export function Spinner({ size = "md", color = "accent" }: SpinnerProps) {
  const inherited = useInheritedTextStyle();
  const style = useResolveClassNames(
    color === "current" ? cn("text-zinc-100", inherited) : "text-accent",
  );
  return (
    <ActivityIndicator
      size={size === "sm" ? "small" : "large"}
      color={style.color}
    />
  );
}
