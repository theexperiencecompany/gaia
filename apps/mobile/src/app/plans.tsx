import type { CheckoutSource } from "@gaia/shared/api/generated";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { PlanOffer } from "@/features/billing/PlanOffer";
import { useSessionStore } from "@/lib/session";

const ASKED_FROM = [
  "mobile_onboarding",
  "mobile_settings",
  "mobile_paywall",
  "mobile_limit_card",
] as const satisfies readonly CheckoutSource[];

/** The offer, over whatever asked for it. */
export default function PlansRoute() {
  const router = useRouter();
  const { source } = useLocalSearchParams<{ source?: string }>();
  const isSignedIn = useSessionStore(({ session }) => session !== null);
  if (!isSignedIn) return <Redirect href="/login" />;
  const askedFrom = ASKED_FROM.find((place) => place === source);
  // A link says no such place; the plan page has its own way to the offer.
  if (!askedFrom) return <Redirect href="/settings/plan" />;
  return <PlanOffer source={askedFrom} onClose={router.back} />;
}
