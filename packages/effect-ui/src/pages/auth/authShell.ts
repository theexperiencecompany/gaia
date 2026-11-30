import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import {
  AUTH_BACKDROP,
  AUTH_CARD,
  AUTH_COLUMN,
  AUTH_IMAGES,
  AUTH_LOGO_ROW,
  AUTH_PAGE,
  AUTH_SUBTITLE,
  AUTH_TITLE,
  HERO_BOTTOM_FADE,
  HERO_FRAME,
  HERO_IMAGE,
  HERO_IMAGE_BOX,
  HERO_OVERLAY,
  HERO_TOP_FADE,
  HERO_TRACK,
  HERO_WRAPPER,
  WALLPAPERS,
} from "./authContent";
import type { TimeOfDay } from "./timeOfDay";

/**
 * `HeroImage` and the `AuthShell` card, ported from
 * `apps/web/src/features/landing/components/hero/HeroImage.tsx` and
 * `apps/web/src/features/auth/components/AuthShell.tsx`.
 *
 * A settled hero: the crossfade's previous layer is gone, the motion frame
 * carries its target `clip-path`, and both `ProgressiveImage` layers have
 * loaded, so the png sits at `opacity-100` over the webp. The parallax listener
 * and the 1.2s preload of the other wallpapers are client behaviour with no
 * settled paint, so neither ships here.
 *
 * `next/image` becomes a plain `<img>` at the same `src`, `width`, `height`
 * and inline size. The optimizer's URL and `srcset` are not reproduced; the
 * wordmark's 1x box is pinned instead (see `WORDMARK_STYLE`).
 */

const wallpaperImage = <M>(h: H<M>, timeOfDay: TimeOfDay) => {
  const wallpaper = WALLPAPERS[timeOfDay];
  return h.div.class(HERO_IMAGE_BOX).children(
    h.img
      .attr("alt", "Hero wallpaper webp")
      .attr("src", wallpaper.webp)
      .attr("width", "1920")
      .attr("height", "1080")
      .attr("sizes", "100vw")
      .attr("loading", "eager")
      .attr("fetchpriority", "high")
      .style({ width: "100%", height: "100%", objectFit: "cover" })
      .class(HERO_IMAGE),
    h.img
      .attr("alt", "Hero wallpaper png")
      .attr("src", wallpaper.png)
      .attr("width", "1920")
      .attr("height", "1080")
      .attr("sizes", "100vw")
      .attr("loading", "lazy")
      .attr("fetchpriority", "low")
      .style({
        width: "100%",
        height: "100%",
        objectFit: "cover",
        position: "absolute",
        top: "0",
        left: "0",
      })
      .class(HERO_OVERLAY),
  );
};

export const heroImage = <M>(h: H<M>, timeOfDay: TimeOfDay) =>
  h.div
    .class(HERO_WRAPPER)
    .children(
      h.div
        .class(HERO_TRACK)
        .children(
          h.div.class(HERO_TOP_FADE),
          h.div.class(HERO_BOTTOM_FADE),
          h.div
            .class(HERO_FRAME)
            .style({ clipPath: "circle(150% at 100% 50%)" })
            .children(wallpaperImage(h, timeOfDay)),
        ),
    );

export interface AuthShellOptions<M> {
  readonly title: string;
  readonly subtitle: string;
  readonly timeOfDay: TimeOfDay;
  readonly children: (h: H<M>) => View.Content<M, never>;
}

/**
 * The wordmark's rendered box. `width={120} height={36}` is what `AuthShell`
 * asks `next/image` for, but Tailwind's `height: auto` wins over the attribute
 * and the browser uses the ratio of the optimizer's 128x37 output, not the
 * source's 2968x866. Pinning that 1x box is what makes the card's height, and
 * every row under the logo, land on the same subpixel as React.
 */
const WORDMARK_STYLE = "width:120px;height:calc(120px * 37 / 128)";

/**
 * The full-screen backdrop and centered glass card the local-mode login and
 * signup pages render. `title` and `subtitle` are the route's own copy.
 */
export const authShell = <M>(
  h: H<M>,
  options: AuthShellOptions<M>,
): View.Content<M, never> =>
  h.div
    .class(AUTH_PAGE)
    .children(
      h.div.class(AUTH_BACKDROP).children(heroImage(h, options.timeOfDay)),
      h.div
        .class(AUTH_COLUMN)
        .children(
          h.div
            .class(AUTH_CARD)
            .children(
              h.div
                .class(AUTH_LOGO_ROW)
                .children(
                  h.img
                    .attr("src", AUTH_IMAGES.wordmark)
                    .attr("alt", "GAIA")
                    .attr("width", "120")
                    .attr("height", "36")
                    .attr("style", WORDMARK_STYLE)
                    .attr("loading", "eager")
                    .attr("fetchpriority", "high"),
                ),
              h.h1.class(AUTH_TITLE).children(options.title),
              h.p.class(AUTH_SUBTITLE).children(options.subtitle),
              options.children(h),
            ),
        ),
    );
