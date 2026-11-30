import {
  type CommunityIntegration,
  type MarketplaceH,
  MarketplaceMessage,
  type MarketplaceModel,
} from "./marketplace.types";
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
} from "./marketplaceClasses";
import { distanceToNow } from "./marketplaceDates";
import { integrationLogoPath, isRenderableIconSrc } from "./marketplaceIcons";
import { glyph, imageIcon } from "./marketplacePageIcons";

const formatCloneCount = (count: number): string =>
  count >= 1000 ? `${(count / 1000).toFixed(1)}k` : String(count);

/** The card's own `getCategoryLabel`, not the browse taxonomy's. */
const cardCategoryLabel = (category: string): string =>
  category.charAt(0).toUpperCase() + category.slice(1).toLowerCase();

/**
 * `IntegrationIcon`: a configured logo first (all platform ids are in the
 * logo map), then the integration's own icon URL, then the package-open
 * fallback. A failed `iconUrl` is remembered in the model and falls back the
 * way React's per-card `hasError` does.
 */
const cardIcon = (
  h: MarketplaceH,
  model: MarketplaceModel,
  integration: CommunityIntegration,
) => {
  const logo = integrationLogoPath(integration.integrationId);
  if (logo !== null)
    return imageIcon(h, logo, `${integration.integrationId} Icon`, 28);

  const iconUrl = integration.iconUrl;
  if (
    iconUrl !== null &&
    isRenderableIconSrc(iconUrl) &&
    !model.brokenIcons.includes(integration.integrationId)
  ) {
    return iconUrl.toLowerCase().endsWith(".svg")
      ? h.img
          .attr("src", iconUrl)
          .attr("alt", "Integration icon")
          .attr("width", "28")
          .attr("height", "28")
          .class(
            "aspect-square object-contain rounded-lg max-w-7 max-h-7 min-w-7 min-h-7",
          )
          .on("error", () =>
            MarketplaceMessage.FailedIcon({
              id: integration.integrationId,
            }),
          )
      : h.img
          .attr("src", iconUrl)
          .attr("alt", "Integration icon")
          .attr("width", "28")
          .attr("height", "28")
          .class(
            "aspect-square object-contain rounded-lg max-w-7 max-h-7 min-w-7 min-h-7",
          )
          .on("error", () =>
            MarketplaceMessage.FailedIcon({
              id: integration.integrationId,
            }),
          );
  }

  return h.div
    .class(CARD_FALLBACK_ICON)
    .children(glyph(h, "PackageOpenIcon", 24));
};

export const card = (
  h: MarketplaceH,
  model: MarketplaceModel,
  integration: CommunityIntegration,
) =>
  h.a
    .key(integration.integrationId)
    .attr("href", `/marketplace/${integration.slug}`)
    .children(
      h.div.class(CARD).children(
        h.div
          .class(CARD_TOP)
          .children(
            h.div
              .class(CARD_ICON_TILE)
              .children(cardIcon(h, model, integration)),
            h.div
              .class(CARD_TEXT)
              .children(
                h.h3.class(CARD_TITLE).children(integration.name),
                h.span
                  .class(CARD_CATEGORY)
                  .children(cardCategoryLabel(integration.category)),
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
