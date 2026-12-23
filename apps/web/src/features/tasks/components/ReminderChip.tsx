import { Tooltip } from "@heroui/react";
import { Notification01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";

/** Marks a to-do GAIA read as only a nudge; pressing it turns it into a full task. */
export function ReminderChip({ onPress }: { onPress: () => void }) {
  return (
    <Tooltip delay={300}>
      <GaiaButton
        size="sm"
        variant="default-soft"
        shape="sm"
        tone="muted"
        hoverTone="bright"
        inset="tight"
        onPress={onPress}
        className="h-6 min-w-0 gap-1 text-[13px]"
      >
        <Notification01Icon className="size-3.5" />
        Reminder
      </GaiaButton>
      <Tooltip.Content>Not just a reminder? Make it a task</Tooltip.Content>
    </Tooltip>
  );
}
