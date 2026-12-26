import type { PurchasePhase } from "@gaia/shared/billing";
import { useState } from "react";
import type { PlanOffer, PlanStore } from "@/features/billing/offers";
import { PURCHASE_PROBLEMS } from "@/features/billing/purchase-problems";
import type { OnboardingPreview } from "./onboarding-previews";

const APPLE_MS = 700;
const IDLE: PurchasePhase = { name: "idle" };

const OFFERS: readonly PlanOffer[] = [
  { length: "monthly", price: "$33.99" },
  {
    length: "yearly",
    price: "$339.99",
    perMonth: "$28.33",
    saving: "Save 17%",
  },
];

const wait = (ms: number) =>
  new Promise<void>((resolve) => setTimeout(resolve, ms));

/** A store with made-up prices, where buying goes the way the preview says. */
export function useFakeStore(
  { shop, buying = { name: "done" } }: OnboardingPreview,
  onPaid: () => void,
): PlanStore | undefined {
  const [status, setStatus] = useState<PlanStore["status"]>(shop ?? "not-sold");
  const [phase, setPhase] = useState<PurchasePhase>(IDLE);
  if (!shop) return undefined;

  const buy = async () => {
    setPhase({ name: "opening" });
    await wait(APPLE_MS);
    if (buying.name === "done") {
      setPhase({ name: "confirming" });
      await wait(APPLE_MS);
      onPaid();
    }
    setPhase(buying);
  };
  return {
    status,
    offers: status === "ready" ? OFFERS : [],
    retry: () => setStatus("ready"),
    phase,
    isBusy: phase.name === "opening",
    problem: phase.name === "failed" ? PURCHASE_PROBLEMS[phase.reason] : null,
    buy: () => void buy(),
    restore: () => undefined,
    dismiss: () => setPhase(IDLE),
  };
}
