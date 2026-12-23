import { Box, Button } from "@card-kit";
import { Tick02Icon } from "@icons";
import type { ReactNode } from "react";

export type EventStatus = "idle" | "loading" | "completed";
export type EventVariant = "display" | "action";

interface EventCardProps {
  eventColor: string;
  status?: EventStatus;
  label?: string;
  children: ReactNode;
  variant?: EventVariant;
  buttonColor?: "primary" | "danger";
  completedLabel?: string;
  icon?: React.ComponentType<{ width?: number; color?: string }>;
  onAction?: () => void;
  isDotted?: boolean;
  opacity?: number;
}

export const EventCard = ({
  eventColor,
  status = "idle",
  label,
  children,
  variant = "display",
  buttonColor = "primary",
  completedLabel = "Completed",
  icon: Icon,
  onAction,
  isDotted = false,
  opacity = 1,
}: EventCardProps) => {
  const hasAction = variant === "action" && onAction;
  const finalOpacity = status === "completed" ? 0.5 : opacity;

  return (
    <Box
      className={`relative flex ${hasAction ? "items-end" : "items-start"} gap-2 rounded-lg p-3 pr-2 pl-5 transition-colors ${isDotted ? "border-2 border-dashed" : ""}`}
      style={{
        ...(isDotted
          ? {
              borderColor: `${eventColor}80`,
              backgroundColor: `${eventColor}10`,
            }
          : {
              backgroundColor: `${eventColor}20`,
            }),
        opacity: finalOpacity,
      }}
    >
      <Box
        className="absolute inset-y-[10%] left-1 w-1 rounded-full"
        style={{
          backgroundColor: eventColor,
        }}
      />

      <Box className="min-w-0 flex-1">
        {label && (
          <Box
            className={`mb-1 text-xs font-medium ${isDotted ? "text-accent" : "text-ink-faint"}`}
          >
            {label}
          </Box>
        )}
        {children}
      </Box>

      {hasAction && (
        <Button
          variant={buttonColor === "danger" ? "danger" : "primary"}
          size="sm"
          isDisabled={status === "completed"}
          isPending={status === "loading"}
          onPress={onAction}
        >
          {status === "loading" ? (
            "Confirm"
          ) : status === "completed" ? (
            <>
              {Icon && <Tick02Icon width={18} />}
              {completedLabel}
            </>
          ) : (
            <>Confirm</>
          )}
        </Button>
      )}
    </Box>
  );
};
