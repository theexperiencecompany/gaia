import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { HomeProps } from "./home.types";
import { HomeGlyph } from "./homeChatDemos";
import { BLUE_STYLE, CTA_CLASS, DARK_STYLE } from "./homeCta";
import { LargeHeader } from "./homeSplits";
import { CONTRIBUTORS_FALLBACK } from "./homeText";

// ---------------------------------------------------------------------------
// Open source
// ---------------------------------------------------------------------------

const ContributorsStrip = <M>(
  h: H<M>,
  contributors: HomeProps["contributors"],
): View.Content<M, never> => {
  if (contributors === null) {
    return h.div
      .class("flex items-center gap-2")
      .children(
        h.div.class(
          "h-6 w-6 animate-spin rounded-full border-2 border-zinc-600 border-t-white sm:h-8 sm:w-8",
        ),
        h.span
          .class("text-sm text-zinc-400 sm:text-base")
          .children(CONTRIBUTORS_FALLBACK),
      );
  }

  const remaining = contributors.total;

  return h.div
    .attr("role", "group")
    .class(
      "flex flex-wrap justify-center max-w-xs sm:max-w-none items-center justify-center h-auto w-max",
    )
    .children(
      contributors.avatars.map((contributor, index) =>
        h.a
          .key(contributor.login)
          .attr("href", contributor.href)
          .attr("target", "_blank")
          .class(
            `flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 w-10 h-10 text-tiny bg-default text-default-foreground rounded-full ring-2 ring-offset-2 ring-offset-background dark:ring-offset-background-dark ring-default ${index === 0 ? "ms-0" : "-ms-2"}`,
          )
          .children(
            h.img
              .attr("src", contributor.avatarUrl)
              .attr("alt", contributor.login)
              .attr("data-slot", "img")
              .attr("data-loaded", "true")
              .class(
                "flex object-cover w-full h-full transition-opacity !duration-500 opacity-100",
              ),
          ),
      ),
      remaining > 0
        ? h.p
            .class("ms-2 text-small font-medium text-foreground text-nowrap")
            .children(`+${remaining} others`)
        : null,
    );
};

export const OpenSource = <M>(
  h: H<M>,
  contributors: HomeProps["contributors"],
): View.Content<M, never> =>
  h.div
    .attr("id", "opensource-section")
    .class(
      "flex flex-col items-center justify-center gap-10 px-4 sm:px-6 lg:px-8",
    )
    .children(
      h.div
        .class(
          "flex w-full max-w-7xl flex-col items-center justify-center rounded-2xl bg-gradient-to-b from-zinc-900 to-zinc-950 px-4 py-6 outline-1 outline-zinc-900 sm:rounded-3xl sm:p-8 lg:rounded-4xl lg:p-10",
        )
        .children(
          LargeHeader(h, {
            heading: "Your data stays yours",
            subHeading:
              "GAIA is fully open source. Run it on your own server, audit every line of code, and never worry about your data being sold or misused.",
          }),
          h.div
            .class("flex -space-x-8 sm:-space-x-12 lg:-space-x-16")
            .children(
              h.img
                .attr("src", "/images/icons/docker3d.webp")
                .attr("alt", "Docker Logo")
                .attr("width", "200")
                .attr("height", "200")
                .attr("loading", "lazy")
                .class(
                  "relative z-[1] h-24 w-24 -rotate-10 sm:h-32 sm:w-32 lg:h-48 lg:w-48 xl:h-[200px] xl:w-[200px]",
                ),
              h.img
                .attr("src", "/images/icons/github3d.webp")
                .attr("alt", "GitHub Logo")
                .attr("width", "200")
                .attr("height", "200")
                .attr("loading", "lazy")
                .class(
                  "relative z-[2] h-24 w-24 rotate-3 sm:h-32 sm:w-32 lg:h-48 lg:w-48 xl:h-[200px] xl:w-[200px]",
                ),
            ),
          h.div
            .class(
              "flex w-full flex-col items-center gap-3 pt-4 sm:gap-4 sm:pt-6",
            )
            .children(
              h.h3
                .class(
                  "w-full text-center text-base font-medium text-zinc-300 sm:text-lg",
                )
                .children("Built by engineers who use it every day"),
              ContributorsStrip(h, contributors),
            ),
          h.div
            .class(
              "flex w-full flex-col gap-3 pt-6 sm:w-auto sm:flex-row sm:pt-8 lg:pt-10",
            )
            .children(
              h.a
                .attr("href", "https://docs.heygaia.io")
                .class("w-full sm:w-auto")
                .children(
                  h.button
                    .class(CTA_CLASS.dark)
                    .style(DARK_STYLE)
                    .children(
                      "Read Docs",
                      HomeGlyph(h, "ArrowRight01Icon", 24, "w-[15px]"),
                    ),
                ),
              h.a
                .attr("href", "https://github.com/theexperiencecompany/gaia")
                .class("w-full sm:w-auto")
                .children(
                  h.button
                    .class(
                      "inline-flex items-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 w-full justify-center rounded-xl before:rounded-xl hover:scale-110 sm:w-auto hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
                    )
                    .style(BLUE_STYLE)
                    .children(
                      "Star on GitHub",
                      h.svg
                        .attr("width", "17")
                        .attr("height", "17")
                        .attr("viewBox", "0 0 15 15")
                        .attr("fill", "none")
                        .attr("xmlns", "http://www.w3.org/2000/svg")
                        .children(
                          h.path
                            .attr(
                              "d",
                              "M7.22303 0.665992C7.32551 0.419604 7.67454 0.419604 7.77702 0.665992L9.41343 4.60039C9.45663 4.70426 9.55432 4.77523 9.66645 4.78422L13.914 5.12475C14.18 5.14607 14.2878 5.47802 14.0852 5.65162L10.849 8.42374C10.7636 8.49692 10.7263 8.61176 10.7524 8.72118L11.7411 12.866C11.803 13.1256 11.5206 13.3308 11.2929 13.1917L7.6564 10.9705C7.5604 10.9119 7.43965 10.9119 7.34365 10.9705L3.70718 13.1917C3.47945 13.3308 3.19708 13.1256 3.25899 12.866L4.24769 8.72118C4.2738 8.61176 4.23648 8.49692 4.15105 8.42374L0.914889 5.65162C0.712228 5.47802 0.820086 5.14607 1.08608 5.12475L5.3336 4.78422C5.44573 4.77523 5.54342 4.70426 5.58662 4.60039L7.22303 0.665992Z",
                            )
                            .attr("fill", "currentColor"),
                        ),
                    ),
                ),
            ),
          h.p
            .class("text-sm text-zinc-500 text-center pt-4")
            .children(
              "Considering self-hosted alternatives? ",
              h.a
                .attr("href", "/compare/openclaw")
                .class(
                  "text-zinc-400 underline underline-offset-2 hover:text-zinc-200 transition-colors",
                )
                .children("GAIA vs OpenClaw."),
            ),
        ),
    );
