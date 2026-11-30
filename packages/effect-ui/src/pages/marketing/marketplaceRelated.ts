import type { View } from "@effect/ui";
import type { CommunityIntegration } from "./marketplace.types";
import { distanceToNow } from "./marketplaceDates";
import type {
  MarketplaceDetailH,
  MarketplaceDetailMessageType,
} from "./marketplaceDetail.types";
import {
  CARD,
  CARD_CATEGORY,
  CARD_CREATOR,
  CARD_CREATOR_AVATAR,
  CARD_CREATOR_NAME,
  CARD_DESCRIPTION,
  CARD_FALLBACK_ICON,
  CARD_FOOTER,
  CARD_GAIA_AVATAR,
  CARD_GAIA_NAME,
  CARD_ICON_TILE,
  CARD_PLATFORM,
  CARD_STAT,
  CARD_STATS,
  CARD_TEXT,
  CARD_TITLE,
  CARD_TOP,
  COMBO_CARD,
  COMBO_COPY,
  COMBO_TITLE,
  DOCS_CARD,
  DOCS_CARD_COPY,
  DOCS_CARD_TITLE,
  DOCS_GRID,
  DOCS_SECTION,
  DOCS_TITLE,
  RELATED_GRID,
  SECTION_COPY,
  SECTION_TITLE,
  WORKFLOW_SECTION,
} from "./marketplaceDetailClasses";
import { integrationLogoPath, isRenderableIconSrc } from "./marketplaceIcons";
import {
  categoryLabel,
  formatCloneCount,
  glyph,
  imageIcon,
} from "./marketplaceUi";

/** `PublicIntegrationCard` at rest: the icon, title, copy, byline and stats. */
const relatedCard = (
  h: MarketplaceDetailH,
  integration: CommunityIntegration,
): View.Content<MarketplaceDetailMessageType, never> => {
  const logo = integrationLogoPath(integration.integrationId);
  const iconUrl = integration.iconUrl;

  const icon =
    logo !== null
      ? imageIcon(h, logo, `${integration.integrationId} Icon`, 28)
      : iconUrl !== null && isRenderableIconSrc(iconUrl)
        ? imageIcon(h, iconUrl, "Integration icon", 28)
        : h.div
            .class(CARD_FALLBACK_ICON)
            .children(glyph(h, "PackageOpenIcon", 24));

  return h.a
    .key(integration.integrationId)
    .attr("href", `/marketplace/${integration.slug}`)
    .children(
      h.div.class(CARD).children(
        h.div
          .class(CARD_TOP)
          .children(
            h.div.class(CARD_ICON_TILE).children(icon),
            h.div
              .class(CARD_TEXT)
              .children(
                h.h3.class(CARD_TITLE).children(integration.name),
                h.span
                  .class(CARD_CATEGORY)
                  .children(categoryLabel(integration.category)),
              ),
          ),
        h.p.class(CARD_DESCRIPTION).children(integration.description),
        h.div.class(CARD_FOOTER).children(
          integration.source === "platform"
            ? h.div
                .class(CARD_PLATFORM)
                .children(
                  h.div
                    .class(CARD_GAIA_AVATAR)
                    .children(
                      h.img
                        .attr("src", "/brand/gaia_logo.svg")
                        .attr("alt", "GAIA")
                        .attr("width", "100")
                        .attr("height", "100")
                        .class("object-contain"),
                    ),
                  h.span.class(CARD_GAIA_NAME).children("GAIA Team"),
                  glyph(h, "CheckmarkBadge01Icon", 15, "shrink-0 text-primary"),
                )
            : h.div.class(CARD_CREATOR).children(
                h.div.class(CARD_CREATOR_AVATAR).children(
                  integration.creator?.picture
                    ? h.img
                        .attr("src", integration.creator.picture)
                        .attr("alt", integration.creator.name ?? "Creator")
                        .attr("width", "100")
                        .attr("height", "100")
                        .class("rounded-full object-cover")
                    : glyph(h, "UserCircle02Icon", 24, "text-zinc-500"),
                ),
                h.span
                  .class(CARD_CREATOR_NAME)
                  .children(integration.creator?.name ?? "Community"),
              ),
          h.div
            .class(CARD_STATS)
            .children(
              integration.source === "platform"
                ? null
                : h.div
                    .class(CARD_STAT)
                    .children(
                      glyph(h, "GitForkIcon", 18),
                      h.span.children(formatCloneCount(integration.cloneCount)),
                    ),
              integration.publishedAt === null
                ? null
                : h.div
                    .class(CARD_STAT)
                    .children(
                      glyph(h, "DateTimeIcon", 18),
                      h.span.children(
                        `${distanceToNow(integration.publishedAt)} ago`,
                      ),
                    ),
            ),
        ),
      ),
    );
};

export const relatedIntegrations = (
  h: MarketplaceDetailH,
  currentSlug: string,
  category: string,
  integrations: readonly CommunityIntegration[],
): View.Content<MarketplaceDetailMessageType, never> | null => {
  const shown = integrations
    .filter((integration) => integration.slug !== currentSlug)
    .slice(0, 6);

  if (shown.length === 0) return null;

  return h.section
    .class(WORKFLOW_SECTION)
    .children(
      h.div.children(
        h.h2.class(SECTION_TITLE).children("Related integrations"),
        h.p
          .class(SECTION_COPY)
          .children(
            `More ${categoryLabel(category)} integrations you can connect to GAIA.`,
          ),
      ),
      h.div
        .class(RELATED_GRID)
        .children(shown.map((integration) => relatedCard(h, integration))),
    );
};

export const automateGuides = (
  h: MarketplaceDetailH,
  combos: readonly {
    readonly slug: string;
    readonly toolA: string;
    readonly toolB: string;
    readonly tagline: string;
  }[],
): View.Content<MarketplaceDetailMessageType, never> | null => {
  if (combos.length === 0) return null;

  return h.section.class(WORKFLOW_SECTION).children(
    h.div.children(
      h.h2
        .class(SECTION_TITLE)
        .children("Automate this integration with other tools"),
      h.p
        .class(SECTION_COPY)
        .children(
          "Step-by-step guides for connecting it to the tools you already use.",
        ),
    ),
    h.div.class(RELATED_GRID).children(
      combos.map((combo) =>
        h.a
          .key(combo.slug)
          .attr("href", `/automate/${combo.slug}`)
          .class(COMBO_CARD)
          .children(
            h.h3.class(COMBO_TITLE).children(`${combo.toolA} + ${combo.toolB}`),
            h.p.class(COMBO_COPY).children(combo.tagline),
          ),
      ),
    ),
  );
};

export const docsGuides = (
  h: MarketplaceDetailH,
  guides: readonly { readonly title: string; readonly url: string }[],
): View.Content<MarketplaceDetailMessageType, never> | null => {
  if (guides.length === 0) return null;

  return h.section
    .class(DOCS_SECTION)
    .children(
      h.h2.class(DOCS_TITLE).children("Guides in the docs"),
      h.div
        .class(DOCS_GRID)
        .children(
          guides.map((guide) =>
            h.a
              .key(guide.url)
              .attr("href", guide.url)
              .class(DOCS_CARD)
              .children(
                h.h3.class(DOCS_CARD_TITLE).children(guide.title),
                h.p.class(DOCS_CARD_COPY).children("docs.heygaia.io"),
              ),
          ),
        ),
    );
};
