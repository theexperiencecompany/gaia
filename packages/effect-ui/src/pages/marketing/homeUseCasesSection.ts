import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { HomeProps } from "./home.types";
import { BLUE_STYLE, CTA_CLASS, SignedUpCta } from "./homeCta";
import { settleText } from "./homeText";
import { HomeUseCaseGrid } from "./homeUseCases";

// ---------------------------------------------------------------------------
// Use cases
// ---------------------------------------------------------------------------

export const UseCasesSectionLanding = <M>(
  h: H<M>,
  useCases: HomeProps["useCases"],
): View.Content<M, never> => {
  const featured = useCases
    .filter((useCase) => useCase.categories.includes("featured"))
    .slice(0, 6);
  const categories = [
    "featured",
    ...Array.from(new Set(useCases.flatMap((useCase) => useCase.categories)))
      .filter((category) => category !== "featured")
      .toSorted((a, b) => a.localeCompare(b)),
  ];

  return h.div
    .class(
      "relative flex flex-col items-center justify-start px-4 py-16 sm:px-6 sm:py-24",
    )
    .children(
      h.div
        .class(
          "relative z-1 flex w-full max-w-7xl flex-col items-center justify-center p-4 sm:p-6 lg:p-7 gap-10",
        )
        .children(
          settleText(h, {
            text: "If you do it, GAIA can automate it",
            as: "h3",
            className: "text-4xl font-serif font-normal!",
          }),
          h.div
            .class("max-w-5xl")
            .children(HomeUseCaseGrid(h, { useCases: featured, categories })),
          h.div.class("mt-2 flex flex-col gap-3 sm:flex-row").children(
            h.a
              .attr("href", "/use-cases")
              .children(
                h.button
                  .class(
                    "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased h-10 px-4 py-2 rounded-xl before:rounded-xl hover:scale-105 gap-1 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
                  )
                  .style(BLUE_STYLE)
                  .children("View More"),
              ),
            SignedUpCta(h, {
              tone: "white",
              className: CTA_CLASS.white,
              text: "Who it's for",
              href: "/for",
            }),
          ),
        ),
    );
};
