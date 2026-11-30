import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import type { CommunityIntegration } from "./marketplace.types";

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const IntegrationTool = Schema.Struct({
  name: Schema.String,
  description: Schema.optional(Schema.NullOr(Schema.String)),
});

const IntegrationCreator = Schema.Struct({
  name: Schema.optional(Schema.NullOr(Schema.String)),
  picture: Schema.optional(Schema.NullOr(Schema.String)),
});

const HowItWorksStep = Schema.Struct({
  title: Schema.String,
  body: Schema.String,
});

const IntegrationFaq = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

const IntegrationContent = Schema.Struct({
  useCases: Schema.optional(Schema.NullOr(Schema.Array(Schema.String))),
  howItWorks: Schema.optional(Schema.NullOr(Schema.Array(HowItWorksStep))),
  faqs: Schema.optional(Schema.NullOr(Schema.Array(IntegrationFaq))),
});

/** `PublicIntegrationDetailResponse`, as the detail page reads it. */
export const PublicIntegration = Schema.Struct({
  integrationId: Schema.String,
  slug: Schema.String,
  name: Schema.String,
  description: Schema.String,
  category: Schema.String,
  iconUrl: Schema.NullOr(Schema.String),
  cloneCount: Schema.Number,
  toolCount: Schema.Number,
  tools: Schema.Array(IntegrationTool),
  publishedAt: Schema.NullOr(Schema.String),
  creator: Schema.NullOr(IntegrationCreator),
  authType: Schema.optional(Schema.NullOr(Schema.String)),
  source: Schema.optional(Schema.NullOr(Schema.String)),
  content: Schema.optional(Schema.NullOr(IntegrationContent)),
});

export type PublicIntegration = typeof PublicIntegration.Type;

/** One related workflow, as `UnifiedWorkflowCard` renders it. */
export const RelatedWorkflow = Schema.Struct({
  id: Schema.String,
  slug: Schema.String,
  title: Schema.String,
  description: Schema.String,
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  icon_color: Schema.optional(Schema.NullOr(Schema.String)),
  steps: Schema.Array(Schema.Struct({ category: Schema.String })),
  creator: Schema.optional(
    Schema.NullOr(
      Schema.Struct({
        id: Schema.optional(Schema.NullOr(Schema.String)),
        name: Schema.optional(Schema.NullOr(Schema.String)),
        avatar: Schema.optional(Schema.NullOr(Schema.String)),
      }),
    ),
  ),
  total_executions: Schema.optional(Schema.NullOr(Schema.Number)),
});

export type RelatedWorkflow = typeof RelatedWorkflow.Type;

const AutomateCombo = Schema.Struct({
  slug: Schema.String,
  toolA: Schema.String,
  toolB: Schema.String,
  tagline: Schema.String,
});

const DocsGuide = Schema.Struct({
  title: Schema.String,
  url: Schema.String,
});

export const MarketplaceDetailProps = Schema.Struct({
  integration: PublicIntegration,
  relatedIntegrations: Schema.Array(
    Schema.Unknown as Schema.Codec<CommunityIntegration>,
  ),
  relatedWorkflows: Schema.Array(RelatedWorkflow),
  automateCombos: Schema.Array(AutomateCombo),
  docsGuides: Schema.Array(DocsGuide),
  comparisonSlug: Schema.optional(Schema.NullOr(Schema.String)),
  alternativeSlug: Schema.optional(Schema.NullOr(Schema.String)),
  /** `siteConfig.url` + `/marketplace/{integrationId}`, the Share copy. */
  shareUrl: Schema.String,
});

export type MarketplaceDetailProps = typeof MarketplaceDetailProps.Type;

export const MarketplaceDetailModel = Schema.Struct({
  openFaq: Schema.NullOr(Schema.String),
  expandedTools: Schema.Array(Schema.String),
  copied: Schema.Boolean,
});

export type MarketplaceDetailModel = typeof MarketplaceDetailModel.Type;

export const MarketplaceDetailMessage = UiSchema.TaggedEnum({
  PressedFaq: { question: Schema.String },
  ToggledTool: { name: Schema.String },
  PressedShare: {},
  CopiedLink: {},
  CopyFailed: {},
});

export type MarketplaceDetailMessageType = typeof MarketplaceDetailMessage.Type;

export type MarketplaceDetailH = H<MarketplaceDetailMessageType>;
