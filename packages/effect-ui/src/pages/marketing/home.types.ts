import { UiSchema } from "@effect/ui";
import { Schema } from "effect";
import { HomeUseCaseSchema } from "./homeUseCases";
import { PricingPlanSchema } from "./pricingPlans";

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const LatestReleaseSchema = Schema.Struct({
  headline: Schema.String,
});

const HomeFaqSchema = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

const ContributorSchema = Schema.Struct({
  login: Schema.String,
  avatarUrl: Schema.String,
  href: Schema.String,
});

const ContributorsSchema = Schema.Struct({
  /** The first eight avatars, in GitHub's order. */
  avatars: Schema.Array(ContributorSchema),
  total: Schema.Number,
});

const OptimizedImageSchema = Schema.Struct({
  src: Schema.String,
  srcSet: Schema.optionalKey(Schema.NullOr(Schema.String)),
  sizes: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

export const HomeProps = Schema.Struct({
  latestRelease: Schema.NullOr(LatestReleaseSchema),
  /** `next/image`'s loader output for the hero, so the img matches the React
   * hero's requested size and srcset. */
  heroWallpaper: OptimizedImageSchema,
  /** The hero's four chat-app icons, in WhatsApp, Slack, Discord, Telegram
   * order: `next/image`'s 28px loader output. */
  heroBotIcons: Schema.Array(OptimizedImageSchema),
  /** The plan catalogue, as `/payments/plans` returns it. */
  plans: Schema.Array(PricingPlanSchema),
  faqs: Schema.Array(HomeFaqSchema),
  useCases: Schema.Array(HomeUseCaseSchema),
  contributors: Schema.NullOr(ContributorsSchema),
  /** `ADVERTISED_PRO_MONTHLY` from apps/web's shared pricing asset. */
  advertisedMonthly: Schema.Struct({
    amount: Schema.Number,
    currency: Schema.String,
  }),
});

export type HomeProps = typeof HomeProps.Type;
export type HomeFaq = typeof HomeFaqSchema.Type;
export type { HomeIcon, HomeUseCase } from "./homeUseCases";

export const HomeModel = Schema.Struct({});

export type HomeModel = typeof HomeModel.Type;

/** The page has no controls; the branch exists so `update` stays total. */
export const HomeMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});
