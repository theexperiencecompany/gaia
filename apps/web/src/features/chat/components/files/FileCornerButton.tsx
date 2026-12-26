import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";

/** The small round button over the top right corner of a file's card. */
export function FileCornerButton({
  label,
  isQuiet = false,
  onPress,
  children,
}: Readonly<{
  label: string;
  /** There only while the card is pointed at or reached by key; always on a touch screen. */
  isQuiet?: boolean;
  onPress: () => void;
  children: ReactNode;
}>) {
  return (
    <GaiaButton
      isIconOnly
      size="sm"
      variant="default-soft"
      aria-label={label}
      onPress={onPress}
      className={cn(
        "absolute -top-1.5 -right-1.5 z-10 h-6 w-6 min-w-0",
        isQuiet &&
          "opacity-0 transition-opacity group-hover/file:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100",
      )}
    >
      {children}
    </GaiaButton>
  );
}
