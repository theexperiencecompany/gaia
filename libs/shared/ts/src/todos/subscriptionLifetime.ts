import type { TriggerSubscriptionView } from "../api/generated";
import { formatDate } from "../utils/dateUtils";

type Lifetime = Pick<
  TriggerSubscriptionView,
  "max_fires" | "fire_count" | "expires_at"
>;

/** How a watch ends, as "2 of 3 fires, ends Wed, Dec 2, 11:00 PM"; null when it never does. */
export function describeSubscriptionLifetime(
  { max_fires, fire_count, expires_at }: Lifetime,
  timeZone?: string,
): string | null {
  const parts: string[] = [];
  if (max_fires !== null) {
    parts.push(
      `${fire_count} of ${max_fires} ${max_fires === 1 ? "fire" : "fires"}`,
    );
  }
  if (expires_at !== null) {
    parts.push(`ends ${formatDate(expires_at, "dayTime", { timeZone })}`);
  }
  return parts.length > 0 ? parts.join(", ") : null;
}
