import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

/**
 * The comparison table /pricing renders below the cards, ported 1:1 from
 * apps/web/src/features/landing/components/sections/ComparisonGrid.tsx and
 * LargeHeader.tsx.
 *
 * LargeHeader's heading and sub-heading are wrapped in the landing page's
 * scroll-reveal (`TextSoftBlurIn` / `SoftBlurInBlock`): they start at
 * `opacity: 0` with a blur and rise into place when the section intersects the
 * viewport. The port keeps that reveal, driven by the page's
 * IntersectionObserver mount, so a capture above the fold sees exactly what
 * the React page shows: the sr-only heading, and the decorative spans still
 * hidden.
 */

const EASE = "cubic-bezier(0.22, 1, 0.36, 1)";

type CellValue =
  | { readonly type: "yes" }
  | { readonly type: "no" }
  | { readonly type: "partial"; readonly label: string }
  | { readonly type: "text"; readonly label: string };

interface CompetitorInfo {
  readonly name: string;
  readonly slug: string | null;
  readonly src: string;
  readonly width: number;
  readonly height: number;
}

const COMPETITORS: readonly CompetitorInfo[] = [
  {
    name: "GAIA",
    slug: null,
    src: "/brand/gaia_logo.png",
    width: 2442,
    height: 2400,
  },
  {
    name: "OpenClaw",
    slug: "openclaw",
    src: "/images/icons/openclaw.svg",
    width: 120,
    height: 120,
  },
  {
    name: "Poke",
    slug: "poke",
    src: "/images/icons/poke.png",
    width: 192,
    height: 192,
  },
  {
    name: "ChatGPT",
    slug: "chatgpt",
    src: "/images/icons/chatgpt.webp",
    width: 320,
    height: 320,
  },
  {
    name: "Claude",
    slug: "claude",
    src: "https://cdn.simpleicons.org/claude/D97757",
    width: 1200,
    height: 630,
  },
  {
    name: "Gemini",
    slug: "gemini",
    src: "/images/icons/gemini.webp",
    width: 1024,
    height: 1024,
  },
];

interface GridRow {
  readonly feature: string;
  readonly values: readonly [
    CellValue,
    CellValue,
    CellValue,
    CellValue,
    CellValue,
    CellValue,
  ];
}

const GRID_ROWS: readonly GridRow[] = [
  {
    feature: "Acts before you ask",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "WhatsApp / Slack / Telegram",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Mobile + Desktop app",
    values: [
      { type: "yes" },
      { type: "partial", label: "CLI" },
      { type: "no" },
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
    ],
  },
  {
    feature: "Open source + self-host",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Zero Technical Setup",
    values: [
      { type: "yes" },
      { type: "no" },
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
    ],
  },
  {
    feature: "Multi-step workflows",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "partial", label: "Basic recipes" },
      { type: "no" },
      { type: "yes" },
      { type: "no" },
    ],
  },
  {
    feature: "Automated todo list",
    values: [
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Community integration marketplace",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Unified view (tasks + email + calendar)",
    values: [
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "partial", label: "Google Workspace only" },
    ],
  },
  {
    feature: "Integrations",
    values: [
      { type: "text", label: "Native + MCP" },
      { type: "text", label: "50+ + 100 skills" },
      { type: "text", label: "~10 services + MCP" },
      { type: "no" },
      { type: "text", label: "MCP connectors" },
      { type: "no" },
    ],
  },
];

/** Tick02Icon from @icons, the glyph PricingCardFeatures draws. */
export const TICK_PATH =
  "M19.6905 5.77665C20.09 6.15799 20.1047 6.79098 19.7234 7.19048L9.22336 18.1905C9.03745 18.3852 8.78086 18.4968 8.51163 18.4999C8.2424 18.5031 7.98328 18.3975 7.79289 18.2071L4.29289 14.7071C3.90237 14.3166 3.90237 13.6834 4.29289 13.2929C4.68342 12.9024 5.31658 12.9024 5.70711 13.2929L8.48336 16.0692L18.2766 5.80953C18.658 5.41003 19.291 5.39531 19.6905 5.77665Z";

const CANCEL_PATH =
  "M17.293 5.29295C17.6835 4.90243 18.3165 4.90243 18.707 5.29295C19.0976 5.68348 19.0976 6.31649 18.707 6.70702L13.4131 12L18.7061 17.293L18.7754 17.3691C19.0954 17.7619 19.0721 18.341 18.7061 18.707C18.3399 19.0731 17.7609 19.0958 17.3682 18.7754L17.292 18.707L11.999 13.414L6.70802 18.706C6.3175 19.0966 5.68449 19.0965 5.29396 18.706C4.90344 18.3155 4.90344 17.6825 5.29396 17.292L10.585 12L5.29298 6.70799L5.22462 6.63182C4.90423 6.23907 4.92691 5.66007 5.29298 5.29393C5.65897 4.92794 6.23811 4.9046 6.63087 5.22459L6.70705 5.29393L11.999 10.5859L17.293 5.29295Z";

const ARROW_RIGHT_PATH =
  "M5 11.0003C4.44771 11.0003 4 11.448 4 12.0003C4.00007 12.5525 4.44776 13.0003 5 13.0003H17.2607C16.7463 13.5738 16.0579 14.219 15.3447 14.8382C14.6123 15.4741 13.8764 16.064 13.3223 16.4964C13.0459 16.7121 12.4886 17.1389 12.3281 17.2601C11.9525 17.6002 11.8876 18.1762 12.1943 18.5931C12.5218 19.0376 13.1481 19.1331 13.5928 18.806C13.7604 18.6794 14.2668 18.2967 14.5527 18.0736C15.1236 17.6281 15.8878 17.0143 16.6553 16.348C17.4177 15.686 18.206 14.9521 18.8115 14.2669C19.1132 13.9255 19.3912 13.5729 19.5986 13.2288C19.7896 12.9121 20 12.4764 20 12.0003L19.9902 11.8236C19.9473 11.4173 19.7656 11.0498 19.5986 10.7728C19.3912 10.4286 19.1132 10.0752 18.8115 9.73371C18.2061 9.04848 17.4177 8.31463 16.6553 7.65266C15.8878 6.98634 15.1236 6.37257 14.5527 5.92707C14.2668 5.70394 13.7604 5.32126 13.5928 5.19465C13.1481 4.86751 12.5227 4.96303 12.1953 5.40754C11.8883 5.82448 11.9524 6.40031 12.3281 6.74055C12.3281 6.74055 12.5751 6.93096 12.6553 6.99152C12.8157 7.11273 13.0459 7.28853 13.3223 7.50422C13.8764 7.93665 14.6123 8.52649 15.3447 9.16242C16.0579 9.78164 16.7463 10.4268 17.2607 11.0003L5 11.0003Z";

/** A decorative icon slot sized by the caller, as each @icons component renders. */
export const icon = <M>(
  h: H<M>,
  options: {
    readonly path: string;
    readonly width: number;
    readonly height: number;
    readonly className: string;
  },
): View.Content<M, never> =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(options.width))
    .attr("height", String(options.height))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(options.className)
    .children(h.path.attr("d", options.path).attr("fill", "currentColor"));

const Tick = <M>(h: H<M>, className: string): View.Content<M, never> =>
  icon(h, { path: TICK_PATH, width: 18, height: 24, className });

const BrandLogo = <M>(
  h: H<M>,
  competitor: CompetitorInfo,
  alt: string,
): View.Content<M, never> =>
  h.div
    .class("relative h-7 w-7 overflow-hidden rounded-md")
    .children(
      h.img
        .attr("src", competitor.src)
        .attr("alt", alt)
        .attr("width", String(competitor.width))
        .attr("height", String(competitor.height))
        .attr("sizes", "28px")
        .class("absolute inset-0 h-full w-full object-contain p-0.5"),
    );

const Cell = <M>(h: H<M>, value: CellValue): View.Content<M, never> => {
  if (value.type === "yes") return Tick(h, "mx-auto text-emerald-400");
  if (value.type === "no") {
    return icon(h, {
      path: CANCEL_PATH,
      width: 18,
      height: 24,
      className: "mx-auto text-zinc-700",
    });
  }
  if (value.type === "partial") {
    return h.span
      .class("text-[11px] leading-snug text-amber-400/90")
      .children(value.label);
  }
  return h.span
    .class("text-[11px] leading-snug text-zinc-300")
    .children(value.label);
};

// ---------------------------------------------------------------------------
// Scroll reveal (LargeHeader)
// ---------------------------------------------------------------------------

/** splitText("char") then groupIntoWords, the decoration TextSoftBlurIn builds. */
const charGroups = (
  text: string,
): readonly {
  readonly chars: readonly string[];
  readonly isSpace: boolean;
}[] => {
  const groups: { chars: string[]; isSpace: boolean }[] = [];
  let word: string[] = [];

  for (const ch of Array.from(text)) {
    if (ch === " ") {
      if (word.length > 0) {
        groups.push({ chars: word, isSpace: false });
        word = [];
      }
      groups.push({ chars: [ch], isSpace: true });
    } else {
      word.push(ch);
    }
  }
  if (word.length > 0) groups.push({ chars: word, isSpace: false });
  return groups;
};

const revealedChar = (
  index: number,
  revealed: boolean,
): Record<string, string> => {
  const delay = 0.03 + index * 0.015;
  return {
    display: "inline-block",
    whiteSpace: "pre",
    paddingBlock: "0.12em",
    marginBlock: "-0.12em",
    paddingInline: "0.05em",
    marginInline: "-0.05em",
    opacity: revealed ? "1" : "0",
    filter: revealed ? "blur(0px)" : "blur(12px)",
    transform: revealed ? "none" : "translateY(16px)",
    transition: `opacity 0.5s ${EASE} ${delay}s, filter 0.5s ${EASE} ${delay}s, transform 0.5s ${EASE} ${delay}s`,
    willChange: revealed ? "auto" : "opacity, filter, transform",
  };
};

/** TextSoftBlurIn's settled markup: sr-only copy, per-character decoration. */
const RevealHeading = <M>(
  h: H<M>,
  text: string,
  className: string,
  revealed: boolean,
): View.Content<M, never> => {
  let index = 0;
  return h.h2.class(className).children(
    h.span.class("sr-only").children(text),
    h.span.attr("aria-hidden", "true").children(
      charGroups(text).map((group) => {
        const start = index;
        const cells = group.chars.map((ch) => {
          const cell = h.span
            .class("sbi-anim")
            .style(revealedChar(index, revealed))
            .children(ch);
          index += 1;
          return cell;
        });
        return h.span
          .key(String(start))
          .style({ display: group.isSpace ? "inline" : "inline-block" })
          .children(cells);
      }),
    ),
  );
};

/** SoftBlurInBlock's settled markup for the sub-heading. */
const RevealBlock = <M>(
  h: H<M>,
  text: string,
  className: string,
  revealed: boolean,
): View.Content<M, never> =>
  h.div
    .class(`${className} sbi-anim`)
    .style({
      opacity: revealed ? "1" : "0",
      filter: revealed ? "blur(0px)" : "blur(12px)",
      transform: revealed ? "none" : "translateY(16px)",
      transition: `opacity 0.55s ${EASE} 0.03s, filter 0.55s ${EASE} 0.03s, transform 0.55s ${EASE} 0.03s`,
      willChange: revealed ? "auto" : "opacity, filter, transform",
    })
    .children(text);

// ---------------------------------------------------------------------------
// Section
// ---------------------------------------------------------------------------

export const ComparisonGrid = <M>(
  h: H<M>,
  revealed: boolean,
): View.Content<M, never> => {
  const headingClass =
    "relative z-2 my-2 text-4xl font-medium sm:text-5xl md:text-7xl font-serif! text-center";

  return h.section
    .class(
      "flex w-full flex-col items-center px-4 pb-24 sm:px-6 sm:pb-32 lg:px-8",
    )
    .children(
      h.div
        .class("flex w-full max-w-6xl flex-col items-center gap-10")
        .children(
          h.div
            .class(
              "flex max-w-(--breakpoint-xl) flex-col items-center text-center",
            )
            .children(
              h.div.class("flex w-full gap-1 items-center justify-center"),
              RevealHeading(
                h,
                "Your chatbot doesn't do this.",
                headingClass,
                revealed,
              ),
              RevealBlock(
                h,
                "Everything ChatGPT does. Plus everything it doesn't.",
                "max-w-(--breakpoint-md) text-base sm:text-xl text-zinc-400 font-light text-center",
                revealed,
              ),
            ),
          h.div
            .class(
              "w-full overflow-x-auto rounded-3xl bg-gradient-to-b from-zinc-900 to-zinc-950 outline outline-1 outline-zinc-900",
            )
            .children(
              h.table.class("w-full min-w-[720px] border-collapse").children(
                h.thead.children(
                  h.tr.children(
                    h.th
                      .class(
                        "w-[200px] px-5 py-3 text-left text-xs font-medium uppercase tracking-widest text-zinc-500",
                      )
                      .children("Feature"),
                    COMPETITORS.map((competitor) =>
                      h.th
                        .key(competitor.name)
                        .class(
                          `px-5 py-3 text-center align-middle${
                            competitor.slug === null ? " bg-primary/5" : ""
                          }`,
                        )
                        .children(
                          competitor.slug === null
                            ? h.span
                                .class("inline-flex")
                                .children(
                                  BrandLogo(h, competitor, competitor.name),
                                )
                            : h.a
                                .attr(
                                  "aria-label",
                                  `Compare with ${competitor.name}`,
                                )
                                .attr("href", `/compare/${competitor.slug}`)
                                .class(
                                  "inline-flex transition-transform hover:scale-110",
                                )
                                .children(BrandLogo(h, competitor, "")),
                        ),
                    ),
                  ),
                ),
                h.tbody.children(
                  GRID_ROWS.map((row, rowIndex) =>
                    h.tr
                      .key(row.feature)
                      .class(
                        `border-t border-zinc-800/60 ${
                          rowIndex % 2 === 0
                            ? "bg-transparent"
                            : "bg-zinc-900/40"
                        }`,
                      )
                      .children(
                        h.td
                          .class("p-5 text-xs font-medium text-zinc-300")
                          .children(row.feature),
                        row.values.map((value, column) =>
                          h.td
                            .key(COMPETITORS[column]?.name ?? `cell-${column}`)
                            .class(
                              `p-5 text-center align-middle${
                                COMPETITORS[column]?.slug === null
                                  ? " bg-primary/5"
                                  : ""
                              }`,
                            )
                            .children(Cell(h, value)),
                        ),
                      ),
                  ),
                ),
              ),
            ),
          h.p.class("text-center text-xs text-zinc-400").children(
            "Sourced from official websites and documentation. ",
            h.a
              .attr("href", "/compare")
              .class(
                "inline-flex items-center gap-1 underline underline-offset-2 transition-colors hover:text-zinc-300",
              )
              .children(
                "See full comparisons",
                h.svg
                  .attr("xmlns", "http://www.w3.org/2000/svg")
                  .attr("width", "12")
                  .attr("height", "12")
                  .attr("viewBox", "0 0 24 24")
                  .attr("fill", "currentColor")
                  .attr("stroke", "none")
                  .attr("stroke-width", "0")
                  .attr("stroke-linecap", "round")
                  .attr("stroke-linejoin", "round")
                  .children(
                    h.path
                      .attr("d", ARROW_RIGHT_PATH)
                      .attr("fill", "currentColor"),
                  ),
              ),
          ),
        ),
    );
};
