import { Chip } from "@card-kit";
import { Calendar03Icon, Clock01Icon, FlashIcon } from "@icons";
import type { TriggerConfig } from "../api/generated";
import { describeCron } from "../utils/cron";

/** The integration event's first words: GMAIL_NEW_GMAIL_MESSAGE reads "Gmail New". */
function eventLabel(slug: string): string {
  return slug
    .split("_")
    .slice(0, 2)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(" ");
}

function triggerLook(trigger: TriggerConfig) {
  const { cron_expression: cron, trigger_name: event } = trigger;
  switch (trigger.type) {
    case "schedule":
      return {
        label: cron ? (describeCron(cron) ?? cron) : "Scheduled",
        icon: Clock01Icon,
        color: "accent" as const,
        fill: "bg-accent/15",
      };
    case "integration":
      return {
        label: event ? eventLabel(event) : "Integration",
        icon: Calendar03Icon,
        color: "default" as const,
        fill: "bg-secondary/15",
      };
    default:
      return {
        label: trigger.type === "manual" ? "Manual" : "Unknown",
        icon: FlashIcon,
        color: "default" as const,
        fill: "bg-zinc-700/50",
      };
  }
}

/** What starts a workflow, in words. */
export function WorkflowTriggerChip({
  trigger,
}: Readonly<{ trigger: TriggerConfig }>) {
  const { label, icon: Icon, color, fill } = triggerLook(trigger);
  return (
    <Chip
      size="sm"
      variant="soft"
      color={color}
      className={`${fill} shrink-0 text-xs font-medium`}
    >
      <Icon className="size-3.5" />
      <Chip.Label>{label}</Chip.Label>
    </Chip>
  );
}
