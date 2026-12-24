import type { PurchasePhase } from "@gaia/shared/billing";

/** What to say when a purchase failed; only where nothing was charged does it say so. */
export const PURCHASE_PROBLEMS = {
  blocked:
    "Purchases are turned off on this iPhone. You can allow them in Screen Time.",
  store: "That payment didn't go through. You haven't been charged.",
  server: "We couldn't reach GAIA. You haven't been charged. Try again.",
  unsure:
    "We couldn't finish that purchase. If Apple charged you, GAIA Pro turns on by itself.",
} as const satisfies Record<
  Extract<PurchasePhase, { name: "failed" }>["reason"],
  string
>;
