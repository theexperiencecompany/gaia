import type { ChatChannelOrder } from "@shared/api/generated";
import type { NotificationPlatform } from "@/features/notification/constants";

/** A place GAIA can reach the user: a chat app, or the GAIA app on their phone. */
export type ReachPlace = ChatChannelOrder["priority"][number];

/** The places GAIA can really reach the user on: the linked chat apps, and a phone with notifications on. */
export const usablePlaces = (
  { phone_reachable }: ChatChannelOrder,
  linked: readonly NotificationPlatform[],
): ReachPlace[] => (phone_reachable ? ["mobile", ...linked] : [...linked]);

/**
 * The stored order restricted to the places the user can be reached on,
 * with any such place the stored order never mentioned appended.
 *
 * The settings list only offers places GAIA can really reach, but the
 * stored list is the full preference — so a newly linked platform has to appear
 * somewhere rather than vanish until the user reorders.
 */
export function usableInPriorityOrder(
  order: readonly ReachPlace[],
  usable: readonly ReachPlace[],
): ReachPlace[] {
  const isUsable = new Set(usable);
  const inOrder = order.filter((place) => isUsable.has(place));
  const seen = new Set(inOrder);
  return [...inOrder, ...usable.filter((place) => !seen.has(place))];
}

/**
 * The full stored order with `first` at the front of the usable places.
 *
 * Chat apps out of use keep their position at the tail, so relinking one later
 * restores the position the user chose for it. A phone out of reach was not among
 * the choices, so it is left out: the server lets it lead once it is in reach.
 */
export function withPlaceFirst(
  order: readonly ReachPlace[],
  usable: readonly ReachPlace[],
  first: ReachPlace,
): ReachPlace[] {
  const isUsable = new Set(usable);
  return [
    first,
    ...usableInPriorityOrder(order, usable).filter((place) => place !== first),
    ...order.filter((place) => !isUsable.has(place) && place !== "mobile"),
  ];
}
