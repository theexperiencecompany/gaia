import { describeCron } from "../../../utils/cron";
import { getTriggerLabel } from "../../../utils/formatters";

/** What starts a workflow, as a draft or a created workflow carries it. */
interface WorkflowTrigger {
  type: string;
  cronExpression?: string | null;
  /** The integration trigger's slug, e.g. GMAIL_NEW_GMAIL_MESSAGE. */
  slug?: string | null;
}

/** GMAIL_NEW_MESSAGE as "Gmail New Message". */
const titleCased = (slug: string) =>
  slug
    .toLowerCase()
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");

/** A schedule in words, or the expression itself as code when it has no wording. */
function scheduleLabel(cron: string): string {
  // Unworded, it is the raw expression, whose `*`s would read as emphasis.
  return describeCron(cron) ?? `\`${cron}\``;
}

/**
 * The trigger as the web card's chip reads, as CommonMark: the schedule in
 * words, the integration event by name, or the trigger type.
 */
export function workflowTriggerLabel(trigger: WorkflowTrigger): string {
  if (trigger.cronExpression) return scheduleLabel(trigger.cronExpression);
  if (trigger.slug) return titleCased(trigger.slug);
  return getTriggerLabel(trigger.type);
}
