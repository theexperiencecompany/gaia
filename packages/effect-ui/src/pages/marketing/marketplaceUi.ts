import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { DETAIL_GLYPHS } from "./detailIcons";
import type {
  MarketplaceDetailH,
  MarketplaceDetailMessageType,
  PublicIntegration,
} from "./marketplaceDetail.types";
import { HEADER_FALLBACK_ICON } from "./marketplaceDetailClasses";
import {
  integrationLogoPath,
  isRenderableIconSrc,
  MARKETPLACE_GLYPHS,
} from "./marketplaceIcons";

/** `getToolCategoryIcon`'s image branch (`AutoInvertIcon`). */
export const imageIcon = <M>(
  h: H<M>,
  src: string,
  alt: string,
  size: number,
): View.Content<M, never> =>
  src.toLowerCase().endsWith(".svg")
    ? h.img
        .attr("alt", alt)
        .attr("width", String(size))
        .attr("height", String(size))
        .attr("src", src)
        .class("aspect-square rounded-[18%] object-contain")
    : h.img
        .attr("alt", alt)
        .attr("width", String(size * 3))
        .attr("height", String(size * 3))
        .attr("src", src)
        .class("aspect-square rounded-[18%] object-contain")
        .style({ width: `${size}px`, height: `${size}px` });

/** `IntegrationIcon`'s header tile at 48px, or its package-open fallback. */
export const IntegrationIcon = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
): View.Content<MarketplaceDetailMessageType, never> => {
  const logo = integrationLogoPath(integration.integrationId);
  if (logo !== null) {
    return imageIcon(h, logo, `${integration.integrationId} Icon`, 48);
  }

  const iconUrl = integration.iconUrl;
  if (iconUrl !== null && isRenderableIconSrc(iconUrl)) {
    return imageIcon(h, iconUrl, `${integration.integrationId} Icon`, 48);
  }

  return h.div
    .class(HEADER_FALLBACK_ICON)
    .children(glyph(h, "PackageOpenIcon", 48));
};

/** A filled glyph from the marketplace port's map or this page's additions. */
export const glyph = <M>(
  h: H<M>,
  name: string,
  size: number,
  className?: string,
): View.Content<M, never> => {
  const data = DETAIL_GLYPHS[name] ?? MARKETPLACE_GLYPHS[name];
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
    (data?.paths ?? []).map((d, index) =>
      h.path.key(String(index)).attr("d", d).attr("fill", "currentColor"),
    ),
  ) as View.Content<M, never>;
};

/** HeroUI's `ChevronRightIcon`/`ChevronLeftIcon` shape for the accordion. */
export const AccordionChevron = <M>(h: H<M>): View.Content<M, never> =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(
      h.path
        .attr("d", "M15.5 19l-7-7 7-7")
        .attr("stroke", "currentColor")
        .attr("stroke-linecap", "round")
        .attr("stroke-linejoin", "round")
        .attr("stroke-width", "1.5"),
    );

export const categoryLabel = (category: string): string =>
  category.charAt(0).toUpperCase() + category.slice(1).toLowerCase();

export const formatCloneCount = (count: number): string =>
  count >= 1000 ? `${(count / 1000).toFixed(1)}k` : String(count);
