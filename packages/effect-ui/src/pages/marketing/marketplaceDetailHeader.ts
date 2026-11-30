import type { View } from "@effect/ui";
import { distanceToNow } from "./marketplaceDates";
import type {
  MarketplaceDetailH,
  MarketplaceDetailMessageType,
  PublicIntegration,
} from "./marketplaceDetail.types";
import { MarketplaceDetailMessage } from "./marketplaceDetail.types";
import {
  HEADER,
  HEADER_ACTIONS,
  HEADER_DESCRIPTION,
  HEADER_ICON_BOX,
  HEADER_TEXT,
  HEADER_TITLE,
  HEADER_TITLE_ROW,
  META_BAR,
  META_CARD,
  META_GAIA_AVATAR,
  META_LABEL,
  META_VALUE,
  META_VALUE_ROW,
  RAISED_BUTTON,
  RAISED_STYLE,
  SHARE_BUTTON,
} from "./marketplaceDetailClasses";
import { glyph, IntegrationIcon } from "./marketplaceUi";

const metaCard = (
  h: MarketplaceDetailH,
  icon: View.Content<typeof MarketplaceDetailMessage.Type, never>,
  label: string,
  value: View.Content<typeof MarketplaceDetailMessage.Type, never>,
): View.Content<MarketplaceDetailMessageType, never> =>
  h.div
    .class(META_CARD)
    .children(
      icon,
      h.div.children(h.div.class(META_LABEL).children(label), value),
    );

export const integrationHeader = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  copied: boolean,
): View.Content<MarketplaceDetailMessageType, never> =>
  h.div.class(HEADER).children(
    h.div
      .class(HEADER_TEXT)
      .children(
        h.div
          .class(HEADER_TITLE_ROW)
          .children(
            h.div
              .class(HEADER_ICON_BOX)
              .children(IntegrationIcon(h, integration)),
            h.h1.class(HEADER_TITLE).children(integration.name),
          ),
        h.p
          .class(HEADER_DESCRIPTION)
          .children(
            integration.description === ""
              ? `Connect ${integration.name} to your AI assistant and automate your ${integration.category} workflows.`
              : integration.description,
          ),
      ),
    h.div.class(HEADER_ACTIONS).children(
      h.button
        .attr("type", "button")
        .attr("tabindex", "0")
        .attr("data-react-aria-pressable", "true")
        .class(SHARE_BUTTON)
        .on("click", MarketplaceDetailMessage.PressedShare())
        .children(
          glyph(h, copied ? "Tick02Icon" : "Copy01Icon", 18),
          copied ? "Copied link" : "Share",
        ),
      h.button
        .attr("type", "button")
        .attr("data-react-aria-pressable", "true")
        .class(RAISED_BUTTON)
        .style(RAISED_STYLE)
        .children("Add to your GAIA"),
    ),
  );

export const integrationMetaBar = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  isNative: boolean,
): View.Content<MarketplaceDetailMessageType, never> => {
  const categoryCard = metaCard(
    h,
    glyph(h, "LayersIcon", 24, "text-zinc-400"),
    "Category",
    h.div
      .class(META_VALUE)
      .children(
        integration.category.charAt(0).toUpperCase() +
          integration.category.slice(1),
      ),
  );

  const creatorCard = isNative
    ? metaCard(
        h,
        h.div
          .class(META_GAIA_AVATAR)
          .children(
            h.img
              .attr("src", "/brand/gaia_logo.svg")
              .attr("alt", "GAIA")
              .attr("width", "100")
              .attr("height", "100")
              .class("object-contain"),
          ),
        "Created by",
        h.div
          .class(META_VALUE_ROW)
          .children(
            "GAIA Team",
            glyph(h, "CheckmarkBadge01Icon", 15, "text-primary"),
          ),
      )
    : metaCard(
        h,
        integration.creator?.picture
          ? h.span
              .class(
                "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-6 w-6",
              )
              .attr("tabindex", "-1")
              .children(
                h.img
                  .attr("src", integration.creator.picture)
                  .attr("width", "24")
                  .attr("height", "24")
                  .class(
                    "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100",
                  ),
              )
          : glyph(h, "UserCircle02Icon", 24, "text-zinc-400"),
        "Created by",
        h.div
          .class(META_VALUE)
          .children(integration.creator?.name ?? "Unknown"),
      );

  const usersCard = metaCard(
    h,
    glyph(h, "GitForkIcon", 24, "text-zinc-400"),
    "Users",
    h.div.class(META_VALUE).children(String(integration.cloneCount)),
  );

  const authType = integration.authType ?? null;
  const authCard = metaCard(
    h,
    glyph(h, "LayersIcon", 24, "text-zinc-400"),
    "Auth",
    h.div
      .class(META_VALUE)
      .children(
        authType === "oauth"
          ? "OAuth"
          : authType === "bearer"
            ? "API Key"
            : "No Auth",
      ),
  );

  const publishedAt = integration.publishedAt;
  const publishedCard = metaCard(
    h,
    glyph(h, "DateTimeIcon", 24, "text-zinc-400"),
    "Published",
    h.div
      .class(META_VALUE)
      .children(
        publishedAt === null ? "N/A" : `${distanceToNow(publishedAt)} ago`,
      ),
  );

  return h.div
    .class(META_BAR)
    .children(
      categoryCard,
      creatorCard,
      isNative ? null : usersCard,
      isNative ? authCard : publishedCard,
    );
};
