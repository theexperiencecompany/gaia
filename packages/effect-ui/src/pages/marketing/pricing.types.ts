import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { PricingPlanSchema } from "./pricingPlans";

const FAQ_ITEM = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

export const PricingProps = Schema.Struct({
  plans: Schema.Array(PricingPlanSchema),
  faqs: Schema.Array(FAQ_ITEM),
  /** `ADVERTISED_PRO_MONTHLY` from apps/web's shared pricing asset. */
  advertisedMonthly: Schema.Struct({
    amount: Schema.Number,
    currency: Schema.String,
  }),
});

export type PricingProps = typeof PricingProps.Type;

export const PricingModel = Schema.Struct({
  isYearly: Schema.Boolean,
  openQuestion: Schema.NullOr(Schema.String),
  comparisonRevealed: Schema.Boolean,
  /** Where the one overlay a page can have is in its life. */
  checkoutPhase: Schema.Literals(["idle", "creating", "open", "confirming"]),
  /** The pay button was pressed in this overlay run; a bare close is not a charge. */
  paymentAttempted: Schema.Boolean,
  checkoutError: Schema.String,
});

export type PricingModel = typeof PricingModel.Type;

export const PricingMessage = UiSchema.TaggedEnum({
  SelectedBillingPeriod: { isYearly: Schema.Boolean },
  PressedQuestion: { question: Schema.String },
  RevealedComparison: {},
  PressedSubscribe: {
    billingCycle: Schema.Literals(["monthly", "yearly"]),
    viewerState: Schema.Literals([
      "unknown",
      "current",
      "subscribedElsewhere",
      "available",
    ]),
  },
  CheckoutEventReceived: { eventType: Schema.String },
  StartedCheckout: {},
  CheckoutFailed: { message: Schema.String },
  CheckoutConfirmed: {},
  CheckoutUnconfirmed: {},
});

export type PricingH = H<typeof PricingMessage.Type>;
