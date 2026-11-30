import type { MarketplaceH } from "./marketplace.types";
import {
  CHEVRON_LEFT_PATH,
  ELLIPSIS_DOTS,
  FORWARD_PATHS,
  MARKETPLACE_GLYPHS,
} from "./marketplaceIcons";

/** One fill glyph, with the attributes gaia-icons sets on its `<svg>` root. */
export const glyph = (
  h: MarketplaceH,
  name: string,
  size: number,
  className?: string,
) => {
  const data = MARKETPLACE_GLYPHS[name] ?? MARKETPLACE_GLYPHS.PackageOpenIcon;
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", data.viewBox)
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
    data.paths.map((d, index) =>
      h.path.key(String(index)).attr("d", d).attr("fill", "currentColor"),
    ),
  );
};

/**
 * `AutoInvertIcon`'s `next/image` output, as a plain image: raster logos keep
 * the 3x intrinsic size with a pinned 28px box, SVGs load unoptimized at 28.
 */
export const imageIcon = (
  h: MarketplaceH,
  src: string,
  alt: string,
  size: number,
) =>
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

/** `@heroui/shared-icons`' `ChevronIcon`, at the Pagination's 1em box. */
export const paginationChevron = (h: MarketplaceH, className?: string) => {
  const base = h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(h.path.attr("d", CHEVRON_LEFT_PATH));
};

export const ellipsis = (h: MarketplaceH, className: string) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("shape-rendering", "geometricPrecision")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .class(className)
    .children(
      ELLIPSIS_DOTS.map((dot) =>
        h.circle
          .key(dot.cx)
          .attr("cx", dot.cx)
          .attr("cy", dot.cy)
          .attr("fill", "currentColor")
          .attr("r", "1"),
      ),
    );

export const forward = (h: MarketplaceH, className: string, before: boolean) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("shape-rendering", "geometricPrecision")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .attr("data-before", before ? "true" : "false")
    .class(className)
    .children(
      FORWARD_PATHS.map((d, index) => h.path.key(String(index)).attr("d", d)),
    );
