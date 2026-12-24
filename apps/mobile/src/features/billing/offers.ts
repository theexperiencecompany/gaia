import type { PurchasePhase } from "@gaia/shared/billing";

export type PlanLength = "monthly" | "yearly";

/** One plan as the store sells it: every price is the store's own text, in the person's currency. */
export interface PlanOffer {
  length: PlanLength;
  /** What is charged each time. */
  price: string;
  /** The same per month, for a plan that is charged less often. */
  perMonth?: string;
  /** What it saves against the other, such as "Save 17%". */
  saving?: string;
}

/** What can be bought here, buying it, and how far that has come. */
export interface PlanStore {
  /** Not sold: a self-hosted server, Android, or before the App Store has the plans. */
  status: "loading" | "ready" | "unreachable" | "not-sold";
  /** Empty until ready. */
  offers: readonly PlanOffer[];
  /** Asks for the plans again once they were unreachable. */
  retry: () => void;
  phase: PurchasePhase;
  /** Something is under way with the store that the plans wait for. */
  isBusy: boolean;
  /** What went wrong, in the words to show. */
  problem: string | null;
  buy: (length: PlanLength) => void;
  /** Looks for a plan already paid for with this store account. */
  restore: () => void;
  /** Leaves a purchase to go on by itself: idle until something new happens. */
  dismiss: () => void;
}
