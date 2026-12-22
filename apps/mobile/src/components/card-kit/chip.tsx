import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Box, Text } from "./elements";

const CHIP_COLORS = {
  default: "bg-zinc-700/40 text-zinc-200",
  accent: "bg-accent/20 text-[#66aaf9]",
  success: "bg-success/20 text-success",
  warning: "bg-warning/20 text-warning",
  danger: "bg-danger/20 text-[#f54180]",
} as const;

interface ChipProps {
  color?: keyof typeof CHIP_COLORS;
  size?: "sm" | "md";
  variant?: "soft";
  className?: string;
  children?: ReactNode;
}

function ChipRoot({
  color = "default",
  size = "md",
  className,
  children,
}: ChipProps) {
  return (
    <Box
      className={cn(
        "flex items-center gap-1 self-start rounded-full",
        size === "sm" ? "px-2 py-0.5 text-xs" : "px-2.5 py-1 text-sm",
        CHIP_COLORS[color],
        className,
      )}
    >
      {children}
    </Box>
  );
}

export const Chip = Object.assign(ChipRoot, { Label: Text });

const CHIP_HUES = {
  secondary: "bg-secondary/20 text-secondary",
  brand: "bg-accent/20 text-accent",
} as const;

export const chipVariants = ({ hue }: { hue: keyof typeof CHIP_HUES }) =>
  CHIP_HUES[hue];
