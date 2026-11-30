import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { HomeGlyphName } from "./homeIcons";
import { HOME_GLYPHS } from "./homeIcons";

// ---------------------------------------------------------------------------
// Glyph
// ---------------------------------------------------------------------------

export const HomeGlyph = <M>(
  h: H<M>,
  name: HomeGlyphName,
  size: number,
  className?: string,
  style?: Readonly<Record<string, string>>,
): View.Content<M, never> => {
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
  const withClass = className === undefined ? base : base.class(className);
  const svg = style === undefined ? withClass : withClass.style(style);

  return svg.children(
    HOME_GLYPHS[name].map((path, index) => {
      const element = h.path
        .key(String(index))
        .attr("d", path.d)
        .attr("fill", "currentColor");
      return path.fillRule === undefined
        ? element
        : element.attr("fill-rule", path.fillRule);
    }),
  );
};
