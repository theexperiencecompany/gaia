import type { CheckoutSource } from "@gaia/shared/api/generated";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { PlanOffer } from "@/features/billing/PlanOffer";
import { useSessionStore } from "@/lib/session";

/** The offer, over whatever asked for it. */
export default function PlansRoute() {
  const router = useRouter();
  const { source } = useLocalSearchParams<{ source: CheckoutSource }>();
  const isSignedIn = useSessionStore(({ session }) => session !== null);
  if (!isSignedIn) return <Redirect href="/login" />;
  return <PlanOffer source={source} onClose={router.back} />;
}
