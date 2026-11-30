import { Command, Component } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Effect, Schema } from "effect";
import { heroBreadcrumbs } from "./heroBreadcrumbs";
import {
  MarketplaceDetailMessage,
  MarketplaceDetailModel as MarketplaceDetailModelSchema,
  MarketplaceDetailProps as MarketplaceDetailPropsSchema,
} from "./marketplaceDetail.types";
import { CONTAINER, PAGE, VIEWPORT } from "./marketplaceDetailClasses";
import {
  integrationRichContent,
  integrationUseCases,
} from "./marketplaceDetailContent";
import {
  integrationHeader,
  integrationMetaBar,
} from "./marketplaceDetailHeader";
import { integrationToolsCard } from "./marketplaceDetailTools";
import {
  automateGuides,
  docsGuides,
  relatedIntegrations,
} from "./marketplaceRelated";
import { relatedWorkflows } from "./marketplaceWorkflows";

export type {
  MarketplaceDetailModel,
  MarketplaceDetailProps,
  PublicIntegration,
  RelatedWorkflow,
} from "./marketplaceDetail.types";
export { MarketplaceDetailMessage } from "./marketplaceDetail.types";
export {
  displayToolDescription,
  displayToolName,
  formatToolName,
} from "./marketplaceToolCopy";

/**
 * `/marketplace/[slug]`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/marketplace/[slug]/page.tsx` and
 * `client.tsx` plus its children: `PageBreadcrumbs`, `IntegrationHeader`,
 * `IntegrationMetaBar`, `IntegrationUseCases`, `IntegrationToolsCard` /
 * `ToolCard` / `ToolDescription`, `IntegrationRelatedWorkflows`,
 * `IntegrationRichContent` (with `FAQAccordion`), `IntegrationRelatedIntegrations`
 * (`PublicIntegrationCard`), `IntegrationAutomateGuides`, `DocsGuidesSection`,
 * `ShareButton` and `RaisedButton`.
 *
 * The React route loads the integration with `getPublicIntegration(slug)` and
 * the related lists on the server, so the branch hands the same objects over
 * as props: no query, and the two branches cannot drift. A slug the API does
 * not know is still `notFound()` at the route, exactly as before.
 *
 * Classes are the ones `@heroui/theme` resolves for each call site:
 * `avatar({ size: "sm" })`, `card()` with the tools card's overrides,
 * `button({ variant: "flat" })` and `button({ variant: "flat", color: "primary" })`,
 * plus `RaisedButton`'s cva output with its custom colour. `next/image` is a
 * plain `<img>` at the same `src` and box; `next/link` is the `<a href>` it
 * renders.
 *
 * Not ported, all listed in the route report:
 *
 * - "Add to your GAIA": the resting button (label, spinner branch, raised
 *   styling) is the same DOM, but the auth check, `/connect` and
 *   `/public/{id}/add` calls, the OAuth redirect and the bearer-token modal stay
 *   React, so pressing it does nothing in this branch.
 * - `ToolCard`'s "View more" appears when the two-line clamp truncates the
 *   description; without layout measurement the port shows it when the copy is
 *   longer than `TOOL_CLAMP_CHARS` characters.
 * - The workflow cards' step icons read the shared tool-icon catalog, which the
 *   React card resolves through `useIntegrationLookup`; the port uses the
 *   vendored `WORKFLOW_TOOL_ICONS` / `WORKFLOW_ICON_SHAPES` data.
 * - Hover-only surfaces (the GAIA Team tooltip, the URL preview on markdown
 *   links) and the Copy/Share toasts stay React.
 */

// ---------------------------------------------------------------------------
// Share
// ---------------------------------------------------------------------------

/** `copyText(shareUrl)`; React's 2s "Copied link" reset and toast stay there. */
export class CopyShareLink extends Command.Service<CopyShareLink>()(
  "Marketing/CopyShareLink",
  {
    args: { url: Schema.String },
    success: MarketplaceDetailMessage,
  },
) {
  static readonly layer = this.toLayer(({ url }: { readonly url: string }) =>
    Effect.tryPromise({
      try: () => navigator.clipboard.writeText(url),
      catch: () => undefined,
    }).pipe(
      Effect.match({
        onSuccess: () => MarketplaceDetailMessage.CopiedLink(),
        onFailure: () => MarketplaceDetailMessage.CopyFailed(),
      }),
    ),
  );
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const MarketplaceDetailPageDef = Html.component({
  name: "MarketingMarketplaceDetailPage",
  props: MarketplaceDetailPropsSchema,
  model: MarketplaceDetailModelSchema,
  message: MarketplaceDetailMessage,
});

export const MarketplaceDetailPageNoDeps = MarketplaceDetailPageDef.make({
  init: ($) => ({
    openFaq: $.props.integration.content?.faqs?.[0]?.question ?? null,
    expandedTools: [],
    copied: false,
  }),

  update: {
    PressedFaq: ($, { question }) =>
      $.evolve({
        openFaq: $.model.openFaq === question ? null : question,
      }),
    ToggledTool: ($, { name }) =>
      $.evolve({
        expandedTools: $.model.expandedTools.includes(name)
          ? $.model.expandedTools.filter((entry) => entry !== name)
          : [...$.model.expandedTools, name],
      }),
    PressedShare: ($) =>
      $.evolve({ copied: true }).run(
        CopyShareLink.make({ url: $.props.shareUrl }),
      ),
    CopiedLink: ($) => $.evolve({ copied: true }),
    CopyFailed: ($) => $.evolve({ copied: false }),
  },

  view: (h, model) => {
    const integration = h.props.integration;
    const isNative = integration.source === "platform";

    return h.div.class(PAGE).children(
      h.div.class(VIEWPORT).children(
        h.div.class(CONTAINER).children(
          heroBreadcrumbs(
            h,
            [
              { label: "Home", href: "/" },
              { label: "Marketplace", href: "/marketplace" },
              {
                label:
                  integration.category.charAt(0).toUpperCase() +
                  integration.category.slice(1),
              },
            ],
            "mb-3",
          ),
          integrationHeader(h, integration, model.copied),
          integrationMetaBar(h, integration, isNative),
          integrationUseCases(h, integration),
          integrationToolsCard(h, integration, model),
          relatedWorkflows(h, h.props.relatedWorkflows),
          integrationRichContent(
            h,
            integration,
            model,
            h.props.comparisonSlug ?? null,
            h.props.alternativeSlug ?? null,
          ),
          relatedIntegrations(
            h,
            integration.slug,
            integration.category,
            h.props.relatedIntegrations,
          ),
          automateGuides(h, h.props.automateCombos),
          docsGuides(h, h.props.docsGuides),
        ),
      ),
    );
  },
});

export const MarketplaceDetailPage = MarketplaceDetailPageNoDeps.pipe(
  Component.provide([CopyShareLink.layer]),
);
