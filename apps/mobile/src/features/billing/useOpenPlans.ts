import type { CheckoutSource } from "@gaia/shared/api/generated";
import { useRouter } from "expo-router";
import { purchaseDesk } from "./purchases";

/** Open the offer, saying where it was asked for. */
export function useOpenPlans() {
  const router = useRouter();
  return (source: CheckoutSource) => {
    purchaseDesk.reset();
    router.push({ pathname: "/plans", params: { source } });
  };
}
