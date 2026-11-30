import type { View } from "@effect/ui";
import { Command, Component, Subscription, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema, Stream } from "effect";
import { dispatchToast } from "../../services/Toast";
import { UtilityIcon } from "./utilityIcons";

/**
 * `/brand`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/brand/page.tsx` and its four components:
 * `DownloadAll.tsx`, `BrandGuidelines.tsx`, `BrandAssets.tsx` (with
 * `DownloadAsset.tsx`) and `BrandColors.tsx` (with its `ColorCard`).
 *
 * The page reads no server data, so it has no queries: the asset list and the
 * colour list are module constants, as they are in React.
 *
 * Every control is wired. Both download buttons are `<a download>` at the same
 * URL and file name the React handlers minted an anchor for, so the browser
 * saves the file without a script. `DownloadAsset`'s format buttons keep their
 * hover-only resting box and reveal on hover or keyboard focus, where React
 * tracked hover in state. `ColorCard` copies the hex through a Command, shows
 * the same tick for two seconds, and raises React's clipboard error toast when
 * the browser refuses.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width`,
 * `height` and class, and `next/link` by the `<a href>` it renders.
 */

/** `COPY_FAILED_MESSAGE` from apps/web/src/lib/clipboard.ts. */
const COPY_FAILED_MESSAGE =
  "Couldn't copy to the clipboard. Select the text and copy it manually.";

/** How long `ColorCard` shows the tick, as React's `setTimeout` does. */
const COPIED_TICK_MS = 2_000;

const BrandModel = Schema.Struct({
  /** The hex copied last; its card shows the tick until the timer lapses. */
  copiedHex: Schema.String,
});

export type BrandModel = typeof BrandModel.Type;

export const BrandMessage = UiSchema.TaggedEnum({
  PressedColor: { hex: Schema.String },
  CopiedColor: { hex: Schema.String },
  FailedCopy: {},
  CopyLapsed: {},
});

type BrandH = H<typeof BrandMessage.Type>;

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

// `button({ color: "primary", size: "md" })`, then the call site's startContent.
const BUTTON_PRIMARY =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover";

// `button({ size: "sm" })` for `DownloadAsset`'s format buttons.
const BUTTON_SM =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 rounded-small [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default text-default-foreground data-[hover=true]:opacity-hover";

const PAGE = "flex min-h-screen w-full justify-center py-28";
const CONTENT =
  "w-full max-w-(--breakpoint-lg) space-y-16 px-4 sm:px-6 lg:px-8";
const SECTION_HEADER = "mx-auto max-w-3xl text-center";
const HEADING = "mb-6 text-4xl font-medium tracking-tight md:text-5xl";
const LEDE = "mb-4 text-lg text-foreground-600 dark:text-foreground-400";
const NOTE = "mb-8 text-sm text-foreground-500";
const PROSE = "space-y-3 text-foreground-600 dark:text-foreground-400";
const SUBSECTION = "mx-auto max-w-3xl";
const SUBSECTION_HEADING = "mb-8 text-3xl font-medium";
const USAGE_GROUP_HEADING = "mb-3 text-xl font-semibold";
const USAGE_BLOCK = "space-y-8";

// ---------------------------------------------------------------------------
// Props (module data in React)
// ---------------------------------------------------------------------------

interface DownloadOption {
  readonly format: string;
  readonly path: string;
}

interface BrandAsset {
  readonly name: string;
  readonly imagePath: string;
  readonly imageAlt: string;
  readonly dark: boolean;
  readonly options: readonly DownloadOption[];
}

interface BrandAssetSection {
  readonly title: string;
  readonly description: string;
  readonly assets: readonly BrandAsset[];
  /** The GAIA logo sits alone, centred in a `max-w-md` column. */
  readonly single?: boolean;
}

const png = (path: string): DownloadOption => ({ format: ".png", path });

const ASSET_SECTIONS: readonly BrandAssetSection[] = [
  {
    title: "GAIA Logo",
    description: "The primary GAIA brand mark",
    single: true,
    assets: [
      {
        name: "GAIA Logo",
        imagePath: "/brand/gaia_logo.svg",
        imageAlt: "The GAIA logo mark on a dark background",
        dark: true,
        options: [
          { format: ".svg", path: "/brand/gaia_logo.svg" },
          png("/brand/gaia_logo.png"),
        ],
      },
    ],
  },
  {
    title: "GAIA Wordmarks",
    description: "Full GAIA wordmarks for various backgrounds",
    assets: [
      {
        name: "GAIA Wordmark Black",
        imagePath: "/brand/gaia_wordmark_black.png",
        imageAlt: "GAIA Wordmark in black",
        dark: false,
        options: [png("/brand/gaia_wordmark_black.png")],
      },
      {
        name: "GAIA Wordmark White",
        imagePath: "/brand/gaia_wordmark_white.png",
        imageAlt: "GAIA Wordmark in white",
        dark: true,
        options: [png("/brand/gaia_wordmark_white.png")],
      },
    ],
  },
  {
    title: "The Experience Company Logo",
    description: "The Experience Company brand mark in multiple variants",
    assets: [
      {
        name: "Experience Logo Black",
        imagePath: "/brand/experience_logo_black.svg",
        imageAlt: "The Experience Company Logo in black",
        dark: false,
        options: [
          { format: ".svg", path: "/brand/experience_logo_black.svg" },
          png("/brand/experience_logo_black.png"),
        ],
      },
      {
        name: "Experience Logo White",
        imagePath: "/brand/experience_logo_white.svg",
        imageAlt: "The Experience Company Logo in white",
        dark: true,
        options: [
          { format: ".svg", path: "/brand/experience_logo_white.svg" },
          png("/brand/experience_logo_white.png"),
        ],
      },
    ],
  },
  {
    title: "Experience Wordmarks",
    description: '"Experience" wordmark variations',
    assets: [
      {
        name: "Experience Wordmark Black",
        imagePath: "/brand/experience_wordmark_black.png",
        imageAlt: "Experience wordmark in black",
        dark: false,
        options: [png("/brand/experience_wordmark_black.png")],
      },
      {
        name: "Experience Wordmark White",
        imagePath: "/brand/experience_wordmark_white.png",
        imageAlt: "Experience wordmark in white",
        dark: true,
        options: [png("/brand/experience_wordmark_white.png")],
      },
    ],
  },
  {
    title: "The Experience Company Full Wordmarks",
    description: 'Complete "The Experience Company" wordmark',
    assets: [
      {
        name: "Full Wordmark Black",
        imagePath: "/brand/experience_full_wordmark_black.png",
        imageAlt: "The Experience Company full wordmark in black",
        dark: false,
        options: [png("/brand/experience_full_wordmark_black.png")],
      },
      {
        name: "Full Wordmark White",
        imagePath: "/brand/experience_full_wordmark_white.png",
        imageAlt: "The Experience Company full wordmark in white",
        dark: true,
        options: [png("/brand/experience_full_wordmark_white.png")],
      },
    ],
  },
];

const BRAND_COLORS = [
  { name: "Primary Blue", hex: "#00BBFF" },
  { name: "Black", hex: "#000000" },
  { name: "White", hex: "#FFFFFF" },
] as const;

const DONT_LIST = [
  "Do not alter, rotate, or modify the logos in any way",
  "Do not change the logo colors outside the approved palette",
  "Do not place logos on busy backgrounds that reduce legibility",
  "Do not stretch or distort the logo proportions",
  "Do not use the logos to imply endorsement without permission",
];

// ---------------------------------------------------------------------------
// Copy (ColorCard's onClick)
// ---------------------------------------------------------------------------

/**
 * `copyWithFeedback` from apps/web/src/lib/clipboard.ts, minus the selection
 * fallback the Chat code toolbar also leaves out: a refused copy raises the
 * same toast React raises, and the card shows no tick.
 */
export class CopyColor extends Command.Service<CopyColor>()(
  "Marketing/CopyColor",
  {
    args: { hex: Schema.String },
    success: BrandMessage,
  },
) {
  static readonly layer = this.toLayer(({ hex }) =>
    Effect.tryPromise({
      try: () => navigator.clipboard.writeText(hex),
      catch: (cause) => cause,
    }).pipe(
      Effect.tapError(() =>
        dispatchToast({ kind: "error", message: COPY_FAILED_MESSAGE }),
      ),
      Effect.match({
        onSuccess: () => BrandMessage.CopiedColor({ hex }),
        onFailure: () => BrandMessage.FailedCopy(),
      }),
    ),
  );
}

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

/** `downloadAsset`'s `download` name: the last segment of the asset path. */
const fileNameOf = (path: string): string =>
  path.split("/").pop() || "download";

/** `DownloadAll`: `downloadAllAssets`' anchor, rendered instead of clicked. */
const DownloadAll = <M>(h: H<M>): View.Content<M, never> =>
  h.a
    .attr("href", "/brand/brand-assets.zip")
    .attr("download", "the-experience-company-brand-assets.zip")
    .class(BUTTON_PRIMARY)
    .children(
      UtilityIcon(h, "Download01Icon", 24, "h-5 w-5"),
      "Download All Assets",
    );

/**
 * `DownloadAsset`: one preview box with its hover-only format controls. React
 * tracks hover in state; the same box reveals on hover or focus-within, and
 * each control is the `<a download>` React's handler minted and clicked.
 */
const DownloadAsset = <M>(
  h: H<M>,
  asset: BrandAsset,
): View.Content<M, never> => {
  const box = asset.dark
    ? "bg-foreground-950 outline-1 outline-zinc-700"
    : "bg-white";

  return h.div
    .class("group relative")
    .key(asset.name)
    .children(
      h.div
        .class(`relative aspect-[4/3] overflow-hidden rounded-3xl ${box}`)
        .children(
          h.div
            .class("flex h-full items-center justify-center p-12")
            .children(
              h.img
                .attr("src", asset.imagePath)
                .attr("alt", asset.imageAlt)
                .attr("width", "800")
                .attr("height", "600")
                .attr("loading", "lazy")
                .class("h-auto w-full object-contain p-10"),
            ),
          h.div
            .class(
              "absolute bottom-4 right-4 flex gap-2 transition-opacity duration-300 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100",
            )
            .children(
              asset.options.map((option) =>
                h.a
                  .class(BUTTON_SM)
                  .key(option.format)
                  .attr("href", option.path)
                  .attr("download", fileNameOf(option.path))
                  .children(
                    UtilityIcon(h, "Download01Icon", 15),
                    option.format,
                  ),
              ),
            ),
        ),
      h.div
        .class("mt-4 text-center")
        .children(h.h3.class("text-sm font-semibold").children(asset.name)),
    );
};

const AssetSection = <M>(
  h: H<M>,
  section: BrandAssetSection,
): View.Content<M, never> =>
  h.section
    .key(section.title)
    .children(
      h.div
        .class("mb-8 text-center")
        .children(
          h.h2.class("mb-3 text-3xl font-medium").children(section.title),
          h.p
            .class("text-foreground-600 dark:text-foreground-400")
            .children(section.description),
        ),
      section.single === true
        ? h.div
            .class("flex justify-center")
            .children(
              h.div
                .class("w-full max-w-md")
                .children(DownloadAsset(h, section.assets[0])),
            )
        : h.div
            .class("grid gap-8 sm:grid-cols-2")
            .children(section.assets.map((asset) => DownloadAsset(h, asset))),
    );

/** `BrandGuidelines`: the naming rules above the asset grid. */
const BrandGuidelines = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(SUBSECTION)
    .children(
      h.h2.class(SUBSECTION_HEADING).children("Naming"),
      h.div
        .class(PROSE)
        .children(
          h.p.children(
            h.strong.children("The Experience Company"),
            ' is our parent company name, building products that create exceptional user experiences. Always use proper capitalization and the full name "The Experience Company".',
          ),
          h.p.children(
            h.strong.children("GAIA"),
            " (General-purpose AI Assistant) is our flagship product, an AI-powered personal assistant. Always spell GAIA in all capitals when referring to our product.",
          ),
        ),
    );

/** `BrandAssets`: the five asset groups. */
const BrandAssets = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class("space-y-24")
    .children(ASSET_SECTIONS.map((section) => AssetSection(h, section)));

/** `ColorCard`: the swatch and its hex, copying on click. */
const ColorCard = (
  h: BrandH,
  color: { readonly name: string; readonly hex: string },
  copied: boolean,
): View.Content<typeof BrandMessage.Type, never> => {
  const black = color.hex === "#000000";

  return h.button
    .class(
      `group relative overflow-hidden rounded-3xl text-left h-50 flex flex-col justify-end ${black ? "outline-1 outline-zinc-700 text-white" : "text-black"}`,
    )
    .key(color.name)
    .attr("type", "button")
    .style({ backgroundColor: color.hex })
    .on("click", BrandMessage.PressedColor({ hex: color.hex }))
    .children(
      h.div
        .class("space-y-2 p-4")
        .children(
          h.h3.class("font-semibold").children(color.name),
          h.div
            .class("space-y-1")
            .children(
              h.div
                .class(
                  "flex items-center justify-between rounded px-2 py-1 text-sm ",
                )
                .children(
                  h.span.children(color.hex),
                  copied
                    ? UtilityIcon(h, "Tick01Icon", 24, "h-4 w-4 text-success")
                    : h.span
                        .class("text-xs opacity-0 group-hover:opacity-100")
                        .children("Copy"),
                ),
            ),
        ),
    );
};

const BrandColors = (
  h: BrandH,
  copiedHex: string,
): View.Content<typeof BrandMessage.Type, never> =>
  h.div.children(
    h.div
      .class("mb-8")
      .children(
        h.h2.class("mb-3 text-3xl font-medium").children("Brand Colors"),
        h.p
          .class("text-foreground-600 dark:text-foreground-400")
          .children(
            "Our primary brand colors. Click any color to copy its hex or RGB value.",
          ),
      ),
    h.div
      .class("grid gap-6 sm:grid-cols-2 lg:grid-cols-3")
      .children(
        BRAND_COLORS.map((color) =>
          ColorCard(h, color, copiedHex === color.hex),
        ),
      ),
  );

const UsageGuidelines = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(SUBSECTION)
    .children(
      h.h2.class(SUBSECTION_HEADING).children("Usage Guidelines"),
      h.div
        .class(USAGE_BLOCK)
        .children(
          h.div.children(
            h.h3.class(USAGE_GROUP_HEADING).children("Logo Usage"),
            h.div
              .class(PROSE)
              .children(
                h.p.children(
                  "Use the full logo with wordmark whenever space allows. For tight layouts or logo grids, the standalone icon is acceptable.",
                ),
                h.p.children(
                  "Monochrome usage is preferred. Use white logos on dark backgrounds and black logos on light backgrounds for optimal visibility and brand consistency.",
                ),
              ),
          ),
          h.div.children(
            h.h3.class(USAGE_GROUP_HEADING).children("Spacing & Sizing"),
            h.div
              .class(PROSE)
              .children(
                h.p.children(
                  "Provide plenty of space around our brand assets. Make them big or make them small, but give them room to breathe. They shouldn't feel cramped or cluttered.",
                ),
                h.p.children(
                  "Maintain clear space around our logos equal to the height of the logo icon. This ensures the logo has room to breathe and maintains visual impact.",
                ),
                h.p.children(
                  "The minimum logo size should be 32px in height for digital use and 0.5 inches for print to maintain legibility.",
                ),
              ),
          ),
          h.div
            .class(
              "rounded-2xl bg-warning-50 p-4 dark:border-warning-900 dark:bg-warning-950",
            )
            .children(
              h.h3
                .class("mb-2 text-lg font-semibold text-warning")
                .children("Don'ts"),
              h.ul
                .class(
                  "list-inside list-disc space-y-1 text-warning-800 dark:text-warning-300 text-sm",
                )
                .children(
                  DONT_LIST.map((line) => h.li.key(line).children(line)),
                ),
            ),
          h.div
            .class(
              "rounded-3xl bg-zinc-800 p-4 dark:border-foreground-800 dark:bg-foreground-950",
            )
            .children(
              h.p
                .class("mb-3")
                .children(
                  h.strong.class("text-zinc-300").children("Important:"),
                  " The provided graphics are proprietary and protected under intellectual property laws. Please do not alter these files in any way, display these graphics in a way that implies a relationship, affiliation, or endorsement by The Experience Company of your product, service, or business, or use these graphics as part of your own product, business, or service's name.",
                ),
              h.p
                .class("text-zinc-300")
                .children(
                  "For questions or special requests, please ",
                  h.a
                    .attr("href", "/contact")
                    .class(
                      "text-primary underline decoration-transparent hover:decoration-current",
                    )
                    .children("contact us"),
                  ".",
                ),
            ),
        ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const BrandPageDef = Html.component({
  name: "MarketingBrandPage",
  model: BrandModel,
  message: BrandMessage,
});

export const BrandPageNoDeps = BrandPageDef.make({
  init: () => ({ copiedHex: "" }),

  update: {
    PressedColor: ($, { hex }) => $.run(CopyColor.make({ hex })),
    CopiedColor: ($, { hex }) => $.evolve({ copiedHex: hex }),
    // The toast is the whole outcome; the card keeps its resting box.
    FailedCopy: ($) => $.model,
    CopyLapsed: ($) => $.evolve({ copiedHex: "" }),
  },

  // React's `setTimeout(() => setCopied(false), 2000)`, as a keyed timer.
  subscriptions: ({ model }) => [
    model.copiedHex === ""
      ? undefined
      : Subscription.make(
          "copied-tick",
          Stream.fromEffect(Effect.sleep(`${COPIED_TICK_MS} millis`)).pipe(
            Stream.as(BrandMessage.CopyLapsed()),
          ),
        ),
  ],

  view: (h, model) =>
    h.div
      .class(PAGE)
      .children(
        h.div
          .class(CONTENT)
          .children(
            h.section.children(
              h.div
                .class(SECTION_HEADER)
                .children(
                  h.h1.class(HEADING).children("GAIA Logo and Brand Assets"),
                  h.p
                    .class(LEDE)
                    .children(
                      "Download the official GAIA logo as SVG or PNG, the GAIA wordmark in black and white, and The Experience Company logos. Use the SVG for print and anything that scales, and the PNG for slides, documents and social posts.",
                    ),
                  h.p
                    .class(NOTE)
                    .children(
                      "These are the assets for GAIA, the proactive AI assistant at heygaia.io, made by The Experience Company. GAIA is not affiliated with the Gaia streaming service or other companies that share the name.",
                    ),
                  DownloadAll(h),
                ),
            ),
            h.section.children(BrandGuidelines(h)),
            h.section.children(BrandAssets(h)),
            h.section.children(BrandColors(h, model.copiedHex)),
            h.section.children(UsageGuidelines(h)),
          ),
      ),
});

export const BrandPage = BrandPageNoDeps.pipe(
  Component.provide([CopyColor.layer]),
);
