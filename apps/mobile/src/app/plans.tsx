import type { CheckoutSource } from "@gaia/shared/api/generated";
import { useLocalSearchParams, useRouter } from "expo-router";
import { PlanOffer } from "@/features/billing/PlanOffer";

/** The offer, over whatever asked for it. */
export default function PlansRoute() {
  const router = useRouter();
  const { source } = useLocalSearchParams<{ source: CheckoutSource }>();
  return <PlanOffer source={source} onClose={router.back} />;
}
