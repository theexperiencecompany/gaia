import type { ConversationPage } from "./history";
import type { ConversationView } from "./types";

/**
 * The seq the next older page is read before once page is taken into view; null when
 * nothing older exists. Items the view already held from before the page keep the
 * cursor it had.
 */
export function olderBefore(
  view: ConversationView,
  page: ConversationPage,
  held: number | null,
): number | null {
  const first = page.items[0]?.seq;
  if (first === undefined || (view.items[0]?.seq ?? first) < first) return held;
  return page.cursor;
}
