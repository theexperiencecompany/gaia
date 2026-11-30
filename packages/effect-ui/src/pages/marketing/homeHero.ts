import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { HomeProps } from "./home.types";
import { DemoWindow, HomeGlyph } from "./homeChatDemos";
import { CTA_CLASS, GetStartedButton } from "./homeCta";
import { settleText, USE_CASE_LABELS } from "./homeText";

// ---------------------------------------------------------------------------
// Hero
// ---------------------------------------------------------------------------

const HERO_TITLE_GRADIENT = "linear-gradient(to bottom, #ffffff, #dbdbdb)";

const HeroBackdrop = <M>(
  h: H<M>,
  wallpaper: HomeProps["heroWallpaper"],
): View.Content<M, never> =>
  h.div.class("absolute inset-0 z-0 h-full w-full").children(
    h.div.class("relative h-full w-full").children(
      h.img
        .attr("src", wallpaper.src)
        .attr("srcset", wallpaper.srcSet ?? undefined)
        .attr("sizes", wallpaper.sizes ?? undefined)
        .attr("alt", "Hero wallpaper webp")
        .attr("width", "1920")
        .attr("height", "1080")
        .attr("fetchpriority", "high")
        .style({
          width: "100%",
          height: "100%",
          objectFit: "cover",
        })
        .class("object-cover transition duration-200 opacity-100"),
      h.img
        .attr("src", wallpaper.src)
        .attr("srcset", wallpaper.srcSet ?? undefined)
        .attr("sizes", wallpaper.sizes ?? undefined)
        .attr("alt", "Hero wallpaper png")
        .attr("width", "1920")
        .attr("height", "1080")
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
        .class("object-cover transition-opacity opacity-100"),
    ),
  );

const BOT_ICONS = [
  {
    alt: "WhatsApp logo",
    className:
      "inline-block size-7 rotate-12 hover:scale-105 transition-transform ml-2",
  },
  {
    alt: "Slack logo",
    className:
      "inline-block size-7 -rotate-12 hover:scale-105 transition-transform",
  },
  {
    alt: "Discord logo",
    className:
      "inline-block size-7 rotate-12 hover:scale-105 transition-transform",
  },
  {
    alt: "Telegram logo",
    className:
      "inline-block size-7 -rotate-12 hover:scale-105 transition-transform mr-1",
  },
] as const;

const BotIcons = <M>(
  h: H<M>,
  icons: HomeProps["heroBotIcons"],
): View.Content<M, never> =>
  h.a.attr("href", "/bots").children(
    BOT_ICONS.map((icon, index) => {
      const image = icons[index];
      return h.img
        .key(icon.alt)
        .attr("src", image?.src ?? "")
        .attr("srcset", image?.srcSet ?? undefined)
        .attr("alt", icon.alt)
        .attr("width", "28")
        .attr("height", "28")
        .class(icon.className);
    }),
  );

export const Hero = <M>(
  h: H<M>,
  latestRelease: HomeProps["latestRelease"],
  wallpaper: HomeProps["heroWallpaper"],
  icons: HomeProps["heroBotIcons"],
): View.Content<M, never> =>
  h.section
    .class(
      "relative flex min-h-screen w-full flex-col items-center justify-center",
    )
    .children(
      HeroBackdrop(h, wallpaper),
      h.div.class("pointer-events-none absolute inset-0 z-0 bg-black/0"),
      h.div.class(
        "pointer-events-none absolute inset-x-0 top-0 z-0 h-[20vh] bg-linear-to-b from-black/70 to-transparent",
      ),
      h.div.class(
        "pointer-events-none absolute inset-x-0 bottom-0 z-0 h-[20vh] bg-linear-to-t from-black to-transparent",
      ),
      h.div
        .class("relative w-full flex-col gap-8 pt-32 pb-20 sm:pt-44 sm:pb-30")
        .children(
          h.div
            .class(
              "relative z-2 flex h-full flex-col items-center justify-start gap-4 bg-transparent",
            )
            .children(
              latestRelease === null
                ? null
                : h.div
                    .class("mx-auto mb-2 flex w-full justify-center")
                    .children(
                      h.a
                        .attr("href", "https://docs.heygaia.io/release-notes")
                        .attr("target", "_blank")
                        .attr("rel", "noopener noreferrer")
                        .class(
                          "group inline-flex items-center gap-2 text-[13px] hover:bg-white/20 rounded-full px-1 py-1 transition hover:scale-105",
                        )
                        .children(
                          h.span
                            .class(
                              "inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold uppercase tracking-[0.12em] bg-white text-black",
                            )
                            .children("New"),
                          h.span
                            .class("max-w-[42ch] truncate text-zinc-50")
                            .children(latestRelease.headline),
                        ),
                    ),
              h.h1
                .attr("aria-label", "Get a workday back every week")
                .class(
                  "max-w-(--breakpoint-2xl) text-center text-[3.2rem] leading-none sm:text-[5.75rem] font-semibold overflow-visible font-serif cursor-default select-none",
                )
                .children(
                  settleText(h, {
                    text: "Get a workday back",
                    as: "span",
                    className: "block",
                    gradient: HERO_TITLE_GRADIENT,
                  }),
                  settleText(h, {
                    text: "every week",
                    as: "span",
                    className: "block",
                    gradient: HERO_TITLE_GRADIENT,
                  }),
                ),
            ),
          h.div
            .class(
              "relative z-2 mt-8 flex flex-col items-center gap-4 bg-transparent sm:mt-10",
            )
            .children(
              h.div
                .class("relative")
                .children(
                  h.div
                    .class(
                      "mb-3 max-w-(--breakpoint-lg) items-center justify-center gap-x-1.5 gap-y-1 px-4 py-0 text-center text-lg leading-7 sm:px-0 sm:text-xl text-zinc-200",
                    )
                    .children(
                      h.span.children(
                        "GAIA watches your inbox, calendar, and tools and acts before you ask.",
                      ),
                      h.br,
                      h.div
                        .class(
                          "inline-flex flex-wrap items-center justify-center gap-y-1 align-middle",
                        )
                        .children(
                          h.span.children("Text it on"),
                          BotIcons(h, icons),
                          h.span.children("or use the web app."),
                        ),
                    ),
                ),
              h.div.class("mt-4 flex gap-8").children(
                h.div.children(
                  GetStartedButton(h, {
                    tone: "blue",
                    className: CTA_CLASS.blue,
                    text: h.div
                      .class("flex items-center gap-1.5")
                      .children(
                        "Sign Up",
                        HomeGlyph(h, "CircleArrowRight02Icon", 20),
                      ),
                  }),
                ),
              ),
            ),
        ),
    );

// ---------------------------------------------------------------------------
// Demo section
// ---------------------------------------------------------------------------

export const DemoSection = <M>(h: H<M>): View.Content<M, never> =>
  h.section
    .class("relative z-20 w-full py-16 sm:py-12 mb-12 sm:mb-16")
    .children(
      h.div.class(
        "pointer-events-none absolute inset-x-0 top-0 z-10 h-[10vh] bg-linear-to-b from-black to-transparent",
      ),
      h.img
        .attr("src", "/images/wallpapers/bands_gradient_1.webp")
        .attr("alt", "")
        .attr("width", "1536")
        .attr("height", "1024")
        .class("absolute inset-0 z-0 h-full w-full object-cover"),
      h.div
        .class("relative z-10")
        .children(
          h.div
            .class("relative flex w-full flex-col items-center")
            .children(
              h.div
                .class("flex w-full justify-center")
                .children(DemoWindow(h, { useCaseLabels: USE_CASE_LABELS })),
            ),
        ),
    );
