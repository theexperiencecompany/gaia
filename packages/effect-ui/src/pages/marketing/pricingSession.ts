import { Query } from "@effect/ui";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import type { MarketingCurrentUser } from "./currentUser";
import type { PlanViewerState, PricingCard } from "./pricingPlans";
import { planViewerState } from "./pricingPlans";

// ---------------------------------------------------------------------------
// Subscription status
// ---------------------------------------------------------------------------

/** The subset of `GET /payments/subscription-status` the cards read. */
export const SubscriptionStatus = Schema.Struct({
  is_subscribed: Schema.Boolean,
  plan_type: Schema.optionalKey(Schema.NullOr(Schema.String)),
  current_plan: Schema.optionalKey(
    Schema.NullOr(Schema.Struct({ name: Schema.String })),
  ),
  subscription: Schema.optionalKey(
    Schema.NullOr(
      Schema.Struct({
        status: Schema.optionalKey(Schema.NullOr(Schema.String)),
      }),
    ),
  ),
});

export type SubscriptionStatus = typeof SubscriptionStatus.Type;

export class GetSubscriptionStatus extends Query.Service<GetSubscriptionStatus>()(
  "Marketing/GetSubscriptionStatus",
  {
    success: SubscriptionStatus,
    error: ApiError,
    // `subscriptionStatusQuery` goes stale after a minute.
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/payments/subscription-status",
          { method: "GET" },
          SubscriptionStatus,
        );
    }),
  );
}

type UserResult = AsyncResult.AsyncResult<MarketingCurrentUser, ApiError>;
type StatusResult = AsyncResult.AsyncResult<SubscriptionStatus, ApiError>;

/** `useCurrentUser().userId`: a pending or failed session read is anonymous. */
export const signedInOf = (result: UserResult): boolean =>
  AsyncResult.match(result, {
    onInitial: () => false,
    onFailure: () => false,
    onSuccess: ({ value }) => value.user_id !== "",
  });

/** `useIsSubscriptionStatusUnknown` keys off missing data, failure included. */
const statusOf = (result: StatusResult): SubscriptionStatus | undefined =>
  AsyncResult.match(result, {
    onInitial: () => undefined,
    onFailure: () => undefined,
    onSuccess: ({ value }) => value,
  });

export const viewerStateOf = (
  user: UserResult,
  status: StatusResult,
  card: Extract<PricingCard, { kind: "priced" }>,
): PlanViewerState => {
  if (!signedInOf(user)) {
    return planViewerState({
      isSubscriptionStatusUnknown: false,
      isCurrentPlan: false,
      hasActiveSubscription: false,
    });
  }

  const subscription = statusOf(status);
  if (subscription === undefined) {
    return planViewerState({
      isSubscriptionStatusUnknown: true,
      isCurrentPlan: false,
      hasActiveSubscription: false,
    });
  }

  return planViewerState({
    isSubscriptionStatusUnknown: false,
    isCurrentPlan: card.isPro
      ? subscription.plan_type === "pro"
      : subscription.current_plan?.name === card.name,
    hasActiveSubscription:
      subscription.is_subscribed === true &&
      subscription.subscription?.status === "active",
  });
};
