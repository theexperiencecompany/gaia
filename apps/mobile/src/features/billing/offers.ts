export type PlanLength = "monthly" | "yearly";

/** One plan as the store sells it: every price is the store's own text, in the person's currency. */
export interface PlanOffer {
  length: PlanLength;
  /** What is charged each time. */
  price: string;
  /** The same per month, for a plan that is charged less often. */
  perMonth?: string;
  /** What it saves against the other, such as "2 months free". */
  saving?: string;
}

/** What can be bought here, and buying it. */
export interface PlanStore {
  offers: readonly PlanOffer[];
  /** Opens the store's own sheet. Closing that is not a failure. */
  buy: (length: PlanLength) => Promise<"bought" | "closed" | "failed">;
  /** Finds a plan already paid for with this store account. */
  restore: () => Promise<"restored" | "nothing" | "failed">;
}
