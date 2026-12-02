import { Chip } from "@heroui/react";
import { Cancel01Icon } from "@icons";
import type { ReactNode } from "react";
import { chipVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { toneVariants } from "@/components/shared/tone";

interface ToolChipProps {
  children: ReactNode;
  /** Shown as a remove button inside the chip when set. */
  onRemove?: () => void;
  removeLabel?: string;
}

/** One tool, command or endpoint an integration exposes, as the sidebar's bordered pill. */
export function ToolChip({ children, onRemove, removeLabel }: ToolChipProps) {
  return (
    <Chip
      variant="tertiary"
      color="default"
      className={shapeVariants({
        shape: "pill",
        className: chipVariants({
          isBordered: true,
          className: toneVariants({
            tone: "dim",
            className: "max-w-full font-light",
          }),
        }),
      })}
    >
      {children}
      {onRemove && (
        <GaiaButton
          size="sm"
          variant="ghost"
          tone="muted"
          isIconOnly
          aria-label={removeLabel}
          className="-mr-1 size-5 shrink-0"
          onPress={onRemove}
        >
          <Cancel01Icon className="size-3" />
        </GaiaButton>
      )}
    </Chip>
  );
}
