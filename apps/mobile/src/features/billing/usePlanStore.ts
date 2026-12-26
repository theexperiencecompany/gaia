import type { PurchasePhase } from "@gaia/shared/billing";
import { useState } from "react";
import type { PlanStore } from "./offers";
import { usePurchaseDesk, usePurchasePhase } from "./purchase-desk";
import { PURCHASE_PROBLEMS } from "./purchase-problems";
import { usePlanOptions } from "./usePlanOptions";
import { useRestore } from "./useRestore";

const IDLE: PurchasePhase = { name: "idle" };

/** The phases that go on without anyone watching, and end by themselves. */
const GOES_ON = new Set<PurchasePhase["name"]>([
  "confirming",
  "unconfirmed",
  "waiting",
]);

/** Onboarding's paywall on the phone's one purchase desk. */
export function usePlanStore(): PlanStore {
  const desk = usePurchaseDesk();
  const current = usePurchasePhase();
  const { options, status, retry } = usePlanOptions();
  const { restore, isRestoring } = useRestore();
  const [isLeft, setIsLeft] = useState(false);
  // Someone who left is not called back for every new try, only for how it ended.
  const phase = isLeft && GOES_ON.has(current.name) ? IDLE : current;

  return {
    status,
    offers: options.map(({ cycle, price, monthly, saving }) => ({
      length: cycle,
      price,
      ...(monthly && { perMonth: monthly }),
      ...(saving && { saving: `Save ${saving}%` }),
    })),
    retry,
    phase,
    isBusy: phase.name === "opening" || isRestoring,
    problem: phase.name === "failed" ? PURCHASE_PROBLEMS[phase.reason] : null,
    buy: (length) => {
      setIsLeft(false);
      // Clears an unanswered request; a paid purchase stays, and is shown again instead of a second sale.
      desk.reset();
      void desk.buy(length, "mobile_onboarding");
    },
    restore,
    dismiss: () => {
      if (GOES_ON.has(current.name)) setIsLeft(true);
      else desk.reset();
    },
  };
}
