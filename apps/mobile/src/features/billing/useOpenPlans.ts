import type { CheckoutSource } from "@gaia/shared/api/generated";
import { useRouter } from "expo-router";
import { usePurchaseDesk } from "./purchase-desk";

/** Open the offer, saying where it was asked for. */
export function useOpenPlans() {
  const router = useRouter();
  const { reset } = usePurchaseDesk();
  return (source: CheckoutSource) => {
    reset();
    router.push({ pathname: "/plans", params: { source } });
  };
}
