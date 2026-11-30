import { Query } from "@effect/ui";
import { Effect, Schema } from "effect";
import { Api, ApiError } from "../../services/Api";

/** The subset of `GET /user/me` this page reads. */
export const OnboardingUser = Schema.Struct({
  user_id: Schema.String,
  name: Schema.optionalKey(Schema.NullOr(Schema.String)),
  email: Schema.optionalKey(Schema.NullOr(Schema.String)),
  onboarding: Schema.optionalKey(
    Schema.Struct({
      completed: Schema.Boolean,
      preferences: Schema.optionalKey(
        Schema.Struct({
          profession: Schema.optionalKey(Schema.NullOr(Schema.String)),
          needs: Schema.optionalKey(Schema.NullOr(Schema.Array(Schema.String))),
          other_need: Schema.optionalKey(Schema.NullOr(Schema.String)),
        }),
      ),
      getting_started_conversation_id: Schema.optionalKey(
        Schema.NullOr(Schema.String),
      ),
    }),
  ),
});

export type OnboardingUser = typeof OnboardingUser.Type;

/** The subset of `GET /payments/subscription-status` the stage gate reads. */
export const SubscriptionStatus = Schema.Struct({
  is_subscribed: Schema.Boolean,
  plan_type: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

export type SubscriptionStatus = typeof SubscriptionStatus.Type;

export const SubmitOnboardingResponse = Schema.Struct({
  success: Schema.Boolean,
});

export class GetOnboardingUser extends Query.Service<GetOnboardingUser>()(
  "Onboarding/GetUser",
  {
    success: OnboardingUser,
    error: ApiError,
    // React's `useCurrentUser` never restales: a save patches it.
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/user/me", { method: "GET" }, OnboardingUser);
    }),
  );
}

export class GetSubscriptionStatus extends Query.Service<GetSubscriptionStatus>()(
  "Onboarding/GetSubscriptionStatus",
  {
    success: SubscriptionStatus,
    error: ApiError,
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
