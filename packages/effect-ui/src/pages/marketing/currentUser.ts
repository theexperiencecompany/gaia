import { Query } from "@effect/ui";
import { Effect, Schema } from "effect";
import { Api, ApiError } from "../../services/Api";

/**
 * The session user the marketing pages branch on, ported from
 * `useCurrentUser()`. The store answers an all-empty record before its fetch
 * lands, so a failed `/user/me` (a visitor) is the same paint as an empty one.
 */

export const MarketingCurrentUser = Schema.Struct({
  user_id: Schema.String,
  email: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

export type MarketingCurrentUser = typeof MarketingCurrentUser.Type;

export class GetMarketingCurrentUser extends Query.Service<GetMarketingCurrentUser>()(
  "Marketing/GetCurrentUser",
  {
    success: MarketingCurrentUser,
    error: ApiError,
    // `useCurrentUser` never restales: mutations patch its store instead.
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request("/user/me", { method: "GET" }, MarketingCurrentUser);
    }),
  );
}
