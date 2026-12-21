import type { RateLimitData } from "../../../chat/types";
import type { Card } from "../types";

const UPGRADE_LABEL = "Upgrade to Pro";
const LIMIT_TITLE = "Limit reached";

/** A limit the user hit: the server's own message, with the upgrade button when one applies to them. */
export function buildRateLimitCards(
  data: Partial<Pick<RateLimitData, "message">> & {
    upgrade_url?: string | null;
  },
): Card[] {
  const card: Card = {
    title: LIMIT_TITLE,
    accent: "warning",
    blocks: data.message ? [{ kind: "text", markdown: data.message }] : [],
    actions: data.upgrade_url
      ? [{ kind: "link", label: UPGRADE_LABEL, url: data.upgrade_url }]
      : [],
  };
  return [card];
}
