/**
 * Rule: a standing upgrade modal keeps the offer and exits it opened with, so a wave of
 * 402s never rewrites it or makes an enforcement wall dismissible, and a wall that is
 * not dismissible closes only when the code forces it (the plan turned paid).
 *
 * Covers apps/web/src/stores/upgradeModalStore.ts (openModal, closeModal), which every
 * 402 handler, the rate-limit toast and the settings upsells raise the one modal through.
 *
 * Bounds: two offers (none, a discount), opened as an enforcement wall or a dismissible
 * upsell from two surfaces; closes by the user or forced.
 */
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

type Offer = "none" | "discount";
type Source = "rate_limit_toast" | "settings_briefings";

const OFFERS = {
  none: undefined,
  discount: { discountCode: "FOUNDER" },
} as const;

/** What the modal showed when it opened, which must hold until it closes. */
let opened: { offer: Offer; dismissible: boolean } | null = null;
/** The user closed a modal that opened as a wall that is not dismissible. */
let wallDismissed = false;
let moves = 0;
const MAX_MOVES = 4;

const modal = () => useUpgradeModalStore.getState();

export const raise = (offer: Offer, dismissible: boolean, source: Source) => {
  if (moves >= MAX_MOVES) return;
  moves += 1;
  if (!modal().open) opened = { offer, dismissible };
  modal().openModal(OFFERS[offer], { dismissible, source });
};

export const userCloses = () => {
  if (moves >= MAX_MOVES || !modal().open) return;
  moves += 1;
  const wasWall = opened?.dismissible === false;
  modal().closeModal();
  if (modal().open) return;
  if (wasWall) wallDismissed = true;
  opened = null;
};

export const planTurnsPaid = () => {
  if (moves >= MAX_MOVES || !modal().open) return;
  moves += 1;
  modal().closeModal({ force: true });
  opened = null;
};

export const standingModalKeepsWhatItOpenedWith = () => {
  const { open, offer, dismissible } = modal();
  if (!open) return opened === null;
  return (
    opened !== null &&
    dismissible === opened.dismissible &&
    (offer?.discountCode ?? null) ===
      (OFFERS[opened.offer]?.discountCode ?? null)
  );
};

export const userNeverDismissesAWall = () => !wallDismissed;
