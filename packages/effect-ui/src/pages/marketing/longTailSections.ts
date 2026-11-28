import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { FaqAccordion, type FaqItem, FaqItemSchema } from "./detailSections";
import { LONG_TAIL_GLYPHS, type LongTailGlyphName } from "./longTailIcons";

/**
 * The widgets the static long-tail landing pages share, ported 1:1 from the
 * React pieces they replace:
 *
 * - `Glyph` — a gaia-icons solid-rounded component from `@icons`.
 * - `IntegrationStrip` (+ `Chip`) — `founders-demo/IntegrationStrip` over
 *   HeroUI's `Chip`.
 * - `SectionHeader` — `founders-demo/SectionHeader` at rest.
 * - `TitledCardGrid`, `NumberedSteps`, `LongTailTable` — the card grid,
 *   `shared/NumberedSteps` and `components/seo/ComparisonTable`.
 * - `FlatBlackButton` — `RaisedButton` with `color="#000000"` inside
 *   `GetStartedButton`.
 * - `ProgressiveImage` — `components/ui/ProgressiveImage` at rest.
 * - `PersonaSEOSection` — `features/landing/components/sections/PersonaSEOSection`.
 *
 * `motion`'s entrance animations are not ported: every widget is the settled
 * frame (opacity 1, no translate), which is what a visitor sees after the
 * reveal. Every class string is the resting DOM React renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

/** One chip in an `IntegrationStrip`: the tool id, its label and its logo. */
export const IntegrationSchema = Schema.Struct({
  id: Schema.String,
  label: Schema.String,
  src: Schema.String,
});

export type Integration = typeof IntegrationSchema.Type;

export const TitledCardSchema = Schema.Struct({
  title: Schema.String,
  description: Schema.String,
});

export type TitledCard = typeof TitledCardSchema.Type;

export const StatSchema = Schema.Struct({
  value: Schema.String,
  label: Schema.String,
});

export const RelatedRoleSchema = Schema.Struct({
  href: Schema.String,
  label: Schema.String,
  description: Schema.String,
});

export const PersonaSEOSchema = Schema.Struct({
  persona: Schema.String,
  painPoints: Schema.Array(Schema.String),
  features: Schema.Array(TitledCardSchema),
  stats: Schema.Array(StatSchema),
  faqs: Schema.Array(FaqItemSchema),
  relatedRoles: Schema.Array(RelatedRoleSchema),
});

export type PersonaSEOProps = typeof PersonaSEOSchema.Type;

export const TableColumnSchema = Schema.Struct({
  label: Schema.String,
  headerClassName: Schema.String,
  cellClassName: Schema.String,
});

export const TableRowSchema = Schema.Struct({
  cells: Schema.Array(Schema.String),
});

export const LongTailTableSchema = Schema.Struct({
  ariaLabel: Schema.String,
  columns: Schema.Array(TableColumnSchema),
  rows: Schema.Array(TableRowSchema),
});

export type LongTailTableProps = typeof LongTailTableSchema.Type;

// ---------------------------------------------------------------------------
// Chip and strip classes
// ---------------------------------------------------------------------------

// `chip({ variant: "flat", color: "primary", size: "md" })`.
const CHIP_PRIMARY =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap bg-primary/20 text-primary-600 px-1 h-7 text-small rounded-full";
const CHIP_PRIMARY_CONTENT = "flex-1 text-inherit font-normal px-2";

// `chip({ variant: "flat", size: "sm" })` merged with the strip's
// "bg-zinc-800 text-zinc-300": size sm sets px-1 h-6 text-tiny and the
// content's `px-1 pl-0.5` (hasStartContent).
const CHIP_MUTED =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap bg-zinc-800 text-zinc-300 px-1 h-6 text-tiny rounded-full";
const CHIP_MUTED_CONTENT = "flex-1 text-inherit font-normal px-1 pl-0.5";

export const STRIP = "mt-6 flex flex-wrap items-center justify-center gap-2";

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

/** One gaia-icons glyph, with the attributes the package sets on its `<svg>`. */
export const Glyph = <M>(
  h: H<M>,
  name: LongTailGlyphName,
  size: number,
  className?: string,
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
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
    LONG_TAIL_GLYPHS[name].map((path, index) => {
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

// ---------------------------------------------------------------------------
// Chips
// ---------------------------------------------------------------------------

/** `Chip variant="flat" color="primary" size="md"`. */
export const PrimaryChip = <M>(
  h: H<M>,
  label: string,
): View.Content<M, never> =>
  h.div
    .class(CHIP_PRIMARY)
    .children(h.span.class(CHIP_PRIMARY_CONTENT).children(label));

/**
 * `getToolCategoryIcon(id, { width: 18, height: 18, showBackground: false })`
 * for an image-backed integration: `AutoInvertIcon`'s `<img>` at 3x intrinsic
 * resolution constrained to the 18px box.
 */
const IntegrationLogo = <M>(
  h: H<M>,
  integration: Integration,
): View.Content<M, never> =>
  h.img
    .attr("alt", `${integration.id} Icon`)
    .attr("src", integration.src)
    .attr("width", "54")
    .attr("height", "54")
    .style({ width: "18px", height: "18px" })
    .class("aspect-square rounded-[18%] object-contain");

/** `founders-demo/IntegrationStrip`: one muted chip per connected tool. */
export const IntegrationStrip = <M>(
  h: H<M>,
  integrations: readonly Integration[],
): View.Content<M, never> =>
  h.div.class(STRIP).children(
    integrations.map((integration) =>
      h.div
        .key(integration.id)
        .class(CHIP_MUTED)
        .children(
          h.span
            .class("mx-1 flex items-center max-h-[80%]")
            .children(IntegrationLogo(h, integration)),
          h.span.class(CHIP_MUTED_CONTENT).children(integration.label),
        ),
    ),
  );

// ---------------------------------------------------------------------------
// Section header
// ---------------------------------------------------------------------------

const SECTION_HEADER_LABEL =
  "mb-4 flex items-center gap-1.5 text-xs font-medium uppercase tracking-widest text-primary";
const SECTION_HEADER_HEADLINE =
  "font-serif mb-5 max-w-5xl text-5xl font-normal text-white sm:text-5xl";
const SECTION_HEADER_COPY =
  "mb-4 max-w-2xl text-lg font-light leading-relaxed text-zinc-400";

/**
 * `SectionHeader` at rest. `integrations` renders the strip and its `mb-10`
 * wrapper; without it the component keeps the empty `mb-10` spacer.
 */
export const SectionHeader = <M>(
  h: H<M>,
  props: {
    readonly label: string;
    readonly headline: string;
    readonly description: string;
    readonly integrations?: readonly Integration[] | undefined;
  },
): View.Content<M, never> =>
  h.div
    .class("flex flex-col items-center text-center")
    .children(
      h.span.class(SECTION_HEADER_LABEL).children(props.label),
      h.h2.class(SECTION_HEADER_HEADLINE).children(props.headline),
      h.p.class(SECTION_HEADER_COPY).children(props.description),
      props.integrations === undefined
        ? h.div.class("mb-10")
        : h.div
            .class("mb-10")
            .children(IntegrationStrip(h, props.integrations)),
    );

// ---------------------------------------------------------------------------
// Titled card grid
// ---------------------------------------------------------------------------

export const CARD_GRID = "grid gap-4 text-left sm:grid-cols-2";
export const TITLED_CARD = "rounded-2xl bg-zinc-800/60 p-6";
export const TITLED_CARD_HEADING = "mb-2 text-lg font-semibold text-white";
export const TITLED_CARD_COPY = "text-sm leading-relaxed text-zinc-400";

/** `TitledCardGrid` from `/open-source-ai-assistant`. */
export const TitledCardGrid = <M>(
  h: H<M>,
  cards: readonly TitledCard[],
): View.Content<M, never> =>
  h.div
    .class(CARD_GRID)
    .children(
      cards.map((card) =>
        h.div
          .key(card.title)
          .class(TITLED_CARD)
          .children(
            h.h3.class(TITLED_CARD_HEADING).children(card.title),
            h.p.class(TITLED_CARD_COPY).children(card.description),
          ),
      ),
    );

// ---------------------------------------------------------------------------
// Numbered steps
// ---------------------------------------------------------------------------

/** `shared/NumberedSteps` at rest. */
export const NumberedSteps = <M>(
  h: H<M>,
  steps: readonly { readonly name: string; readonly body: string }[],
): View.Content<M, never> =>
  h.ol.class("space-y-4 text-left").children(
    steps.map((step, index) =>
      h.li
        .key(step.name)
        .class("flex items-start gap-4 rounded-2xl bg-zinc-800/60 p-5")
        .children(
          h.span
            .class(
              "flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-emerald-400/10 text-sm font-semibold text-emerald-400",
            )
            .children(String(index + 1)),
          h.div
            .class("min-w-0 flex-1")
            .children(
              h.h3
                .class("mb-1 text-base font-semibold text-white")
                .children(step.name),
              h.div
                .class("text-sm leading-relaxed text-zinc-400")
                .children(step.body),
            ),
        ),
    ),
  );

// ---------------------------------------------------------------------------
// Comparison table
// ---------------------------------------------------------------------------

// `components/seo/ComparisonTable` over HeroUI's `Table` with `removeWrapper`,
// after the call site's `classNames` merge.
const TABLE_WRAPPER =
  "flex flex-col relative gap-4 w-full overflow-hidden rounded-3xl bg-zinc-800";
const TABLE = "h-auto table-auto w-full min-w-full";
const THEAD =
  "[&>tr]:first:rounded-lg after:content-[''] after:table-row after:h-[5px] [&>tr]:border-b [&>tr]:border-zinc-700";
const TBODY = "after:block";
const ROW =
  "group/tr outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 border-b border-zinc-700/50 transition-colors hover:bg-white/[0.02]";
const TH =
  "group/th px-3 h-10 align-middle whitespace-nowrap first:rounded-s-lg last:rounded-e-lg data-[sortable=true]:cursor-pointer data-[hover=true]:text-foreground-400 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-start bg-zinc-800 text-sm font-medium";
const TD_LAYOUT = "relative align-middle whitespace-normal";
const TD_FILL =
  "[&>*]:z-1 [&>*]:relative outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 before:pointer-events-none before:content-[''] before:absolute before:z-0 before:inset-0 before:opacity-0 data-[selected=true]:before:opacity-100 group-data-[disabled=true]/tr:text-foreground-300 group-data-[disabled=true]/tr:cursor-not-allowed before:bg-default/60 data-[selected=true]:text-default-foreground first:before:rounded-s-lg last:before:rounded-e-lg text-start text-sm px-4 py-4";
const TD = `${TD_LAYOUT} font-normal ${TD_FILL}`;
const TD_ROWHEADER = `${TD_LAYOUT} ${TD_FILL}`;

/** The shared HeroUI comparison table for any column count. */
export const LongTailTable = <M>(
  h: H<M>,
  props: LongTailTableProps,
): View.Content<M, never> =>
  h.div.class(TABLE_WRAPPER).children(
    h.table
      .attr("aria-label", props.ariaLabel)
      .attr("role", "grid")
      .attr("tabindex", "0")
      .class(TABLE)
      .children(
        h.thead
          .attr("role", "rowgroup")
          .class(THEAD)
          .children(
            h.tr
              .attr("role", "row")
              .class(ROW)
              .children(
                props.columns.map((column, index) =>
                  h.th
                    .key(column.label)
                    .attr("role", "columnheader")
                    .attr("aria-colindex", String(index + 1))
                    .class(`${TH} ${column.headerClassName}`)
                    .children(column.label),
                ),
              ),
          ),
        h.tbody
          .attr("role", "rowgroup")
          .class(TBODY)
          .children(
            props.rows.map((row, rowIndex) =>
              h.tr
                .key(String(rowIndex))
                .attr("role", "row")
                .attr("data-first", rowIndex === 0 ? "true" : undefined)
                .attr(
                  "data-last",
                  rowIndex === props.rows.length - 1 ? "true" : undefined,
                )
                .attr("data-odd", rowIndex % 2 === 1 ? "true" : undefined)
                .class(ROW)
                .children(
                  props.columns.map((column, columnIndex) => {
                    const cellClass =
                      columnIndex === 0
                        ? `${TD_ROWHEADER} ${column.cellClassName}`
                        : `${TD} ${column.cellClassName}`;
                    return h.td
                      .key(column.label)
                      .attr(
                        "role",
                        columnIndex === 0 ? "rowheader" : "gridcell",
                      )
                      .class(cellClass)
                      .children(h.span.children(row.cells[columnIndex] ?? ""));
                  }),
                ),
            ),
          ),
      ),
  );

// ---------------------------------------------------------------------------
// CTA
// ---------------------------------------------------------------------------

// `RaisedButton` with `color="#000000"` (the flat black treatment) and
// `GetStartedButton`'s `rounded-xl before:rounded-xl duration-400 ease-out
// group shadow-black hover:scale-110`, with the call site's
// "text-base h-12 rounded-2xl" merged in.
const FLAT_BLACK_BUTTON =
  "before:hidden inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground hover:bg-primary/90 border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:from-white/20 before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 px-4 py-2 text-base h-12 rounded-2xl before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110";

// `FLAT_BLACK_STYLE` from `components/ui/raised-button`.
const FLAT_BLACK_STYLE = {
  background: "linear-gradient(to bottom, #444, #000)",
  borderColor: "#111113",
  color: "#ffffff",
  boxShadow: "none",
} as const;

/** `GetStartedButton` with `btnColor="#000000"` and its resting button. */
export const FlatBlackButton = <M>(
  h: H<M>,
  props: { readonly href: string; readonly label: string },
): View.Content<M, never> =>
  h.div
    .class("relative z-2 flex flex-col items-center gap-4 group")
    .children(
      h.a
        .attr("href", props.href)
        .children(
          h.button
            .style(FLAT_BLACK_STYLE)
            .class(FLAT_BLACK_BUTTON)
            .children(h.span.class("px-3").children(props.label)),
        ),
    );

// ---------------------------------------------------------------------------
// Progressive image
// ---------------------------------------------------------------------------

const PROGRESSIVE_IMAGE = "object-cover transition duration-200 opacity-100";
const PROGRESSIVE_OVERLAY = "object-cover transition-opacity opacity-100";

/**
 * `components/ui/ProgressiveImage` at rest: the webp layer and the same
 * wallpaper as the lazy png layer, settled at opacity 1.
 */
export const ProgressiveBackground = <M>(
  h: H<M>,
  props: {
    readonly webpSrc: string;
    readonly pngSrc: string;
    readonly alt: string;
  },
): View.Content<M, never> =>
  h.div.class("relative h-full w-full").children(
    h.img
      .attr("src", props.webpSrc)
      .attr("alt", `${props.alt} webp`)
      .attr("width", "1920")
      .attr("height", "1080")
      .attr("fetchpriority", "high")
      .style({ width: "100%", height: "100%", objectFit: "cover" })
      .class(PROGRESSIVE_IMAGE),
    h.img
      .attr("src", props.pngSrc)
      .attr("alt", `${props.alt} png`)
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
      .class(PROGRESSIVE_OVERLAY),
  );

// ---------------------------------------------------------------------------
// Persona SEO section
// ---------------------------------------------------------------------------

const PERSONA_WRAPPER = "mx-auto max-w-4xl px-6 pb-24 pt-4";
const PERSONA_STATS = "mb-16 grid grid-cols-2 gap-4 sm:grid-cols-4";
const PERSONA_STAT_CARD = "rounded-2xl bg-zinc-800/60 p-5 text-center";
const PERSONA_STAT_VALUE = "mb-1 text-2xl font-semibold text-primary";
const PERSONA_STAT_LABEL = "text-sm text-zinc-400";
const PERSONA_HEADING = "mb-6 text-3xl font-semibold text-white";
const PERSONA_PAIN_ITEM =
  "flex items-start gap-3 rounded-2xl bg-zinc-800/60 p-5";
const PERSONA_FEATURE_CARD = "rounded-3xl bg-zinc-800/60 p-6";
const PERSONA_FEATURE_TITLE = "mb-3 text-lg font-medium text-emerald-400";
const PERSONA_RELATED_CARD =
  "group rounded-2xl bg-zinc-800/60 p-5 transition-colors hover:bg-zinc-700/50";

/** `PersonaSEOSection`: stats, pain points, features, FAQ and related roles. */
export const PersonaSEOSection = <M>(
  h: H<M>,
  props: PersonaSEOProps,
  openQuestion: string | null,
  press: (question: string) => M,
  idPrefix: string,
): View.Content<M, never> =>
  h.div
    .class(PERSONA_WRAPPER)
    .children(
      h.section
        .class(PERSONA_STATS)
        .children(
          props.stats.map((stat) =>
            h.div
              .key(stat.label)
              .class(PERSONA_STAT_CARD)
              .children(
                h.p.class(PERSONA_STAT_VALUE).children(stat.value),
                h.p.class(PERSONA_STAT_LABEL).children(stat.label),
              ),
          ),
        ),
      h.section
        .class("mb-16")
        .children(
          h.h2
            .class(PERSONA_HEADING)
            .children(`Challenges ${props.persona} Face Every Day`),
          h.div
            .class("space-y-3")
            .children(
              props.painPoints.map((point) =>
                h.div
                  .key(point)
                  .class(PERSONA_PAIN_ITEM)
                  .children(
                    h.span
                      .class("mt-0.5 shrink-0 text-red-400")
                      .children("\u2715"),
                    h.p.class("leading-relaxed text-zinc-300").children(point),
                  ),
              ),
            ),
        ),
      h.section
        .class("mb-16")
        .children(
          h.h2
            .class(PERSONA_HEADING)
            .children(`How GAIA Helps ${props.persona}`),
          h.div
            .class("grid gap-6 md:grid-cols-2")
            .children(
              props.features.map((feature) =>
                h.div
                  .key(feature.title)
                  .class(PERSONA_FEATURE_CARD)
                  .children(
                    h.h3.class(PERSONA_FEATURE_TITLE).children(feature.title),
                    h.p
                      .class("leading-relaxed text-zinc-400")
                      .children(feature.description),
                  ),
              ),
            ),
        ),
      props.faqs.length === 0
        ? null
        : h.section
            .class("mb-16")
            .children(
              h.h2
                .class(PERSONA_HEADING)
                .children("Frequently Asked Questions"),
              FaqAccordion(h, props.faqs, openQuestion, press, idPrefix),
            ),
      h.section.children(
        h.h2.class(PERSONA_HEADING).children("GAIA for Other Roles"),
        h.div
          .class("grid gap-4 sm:grid-cols-3")
          .children(
            props.relatedRoles.map((role) =>
              h.a
                .key(role.href)
                .attr("href", role.href)
                .class(PERSONA_RELATED_CARD)
                .children(
                  h.h3
                    .class(
                      "mb-2 text-base font-medium text-white transition-colors group-hover:text-primary",
                    )
                    .children(role.label),
                  h.p
                    .class("text-sm leading-relaxed text-zinc-400")
                    .children(role.description),
                ),
            ),
          ),
      ),
    );

/** The FAQ list type the persona section and the long-tail pages share. */
export type { FaqItem };
