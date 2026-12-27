import { HourglassIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { parseISO } from "date-fns";

import { LinkButton } from "@/components/shared/LinkButton";
import { USAGE_PATH } from "@/features/tasks/constants";
import { atMoment } from "@/features/tasks/model/momentWords";

/** Why nothing moves while the user's AI usage is used up, and when GAIA goes on by itself. */
export function UsageHold({
  backAt,
}: {
  /** ISO, when there is usage again. */
  backAt: string;
}) {
  return (
    <div
      role="status"
      className={surfaceVariants({
        tone: "panel",
        className:
          "flex flex-wrap items-center gap-x-3 gap-y-3 text-sm leading-5",
      })}
    >
      <HourglassIcon className="size-5 shrink-0 text-warning" />
      <p className="min-w-60 flex-1 text-ink-body">
        <span className="font-medium text-ink">
          Your AI usage is used up for now.
        </span>{" "}
        GAIA goes on with your tasks {atMoment(parseISO(backAt))}.
      </p>
      <LinkButton href={USAGE_PATH} size="sm" variant="default-soft">
        See usage
      </LinkButton>
    </div>
  );
}
