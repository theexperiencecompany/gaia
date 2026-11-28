import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * The widgets both programmatic comparison templates share, ported 1:1 from
 * the React pieces they replace:
 *
 * - `Breadcrumbs` — `components/seo/PageBreadcrumbs` over HeroUI Breadcrumbs.
 * - `ComparisonTable` — `components/seo/ComparisonTable` over HeroUI Table.
 * - `Prose` — `components/seo/ProseParagraphs`.
 * - `FaqAccordion` — `components/seo/FAQAccordion` over the HeroUI light
 *   Accordion, first answer open and one open at a time.
 * - `DocsGuides`, `LinkCardGrid` — `components/seo/DocsGuidesSection` and the
 *   related-link cards the two templates render by hand.
 *
 * Every class string below is the resting DOM React renders, read off the
 * HeroUI theme slots with the call site's `classNames` merged in. A closed
 * accordion answer is `height: 0` in HeroUI; the port's `hidden` attribute
 * paints the same pixels and keeps the answer out of the accessibility tree.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export const FaqItemSchema = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

export type FaqItem = typeof FaqItemSchema.Type;

/** A breadcrumb trail entry; the current page's crumb carries no `href`. */
export const CrumbSchema = Schema.Struct({
  label: Schema.String,
  href: Schema.NullOr(Schema.String),
});

export type Crumb = typeof CrumbSchema.Type;

export const ComparisonRowSchema = Schema.Struct({
  feature: Schema.String,
  gaia: Schema.String,
  competitor: Schema.String,
});

export type ComparisonRow = typeof ComparisonRowSchema.Type;

export const ComparisonTablePropsSchema = Schema.Struct({
  heading: Schema.String,
  ariaLabel: Schema.String,
  columns: Schema.Struct({
    feature: Schema.String,
    gaia: Schema.String,
    competitor: Schema.String,
  }),
  rows: Schema.Array(ComparisonRowSchema),
});

export type ComparisonTableProps = typeof ComparisonTablePropsSchema.Type;

/** A related-link card: an `<a>` with a heading and a one-line description. */
export const LinkCardSchema = Schema.Struct({
  href: Schema.String,
  title: Schema.String,
  description: Schema.String,
});

export type LinkCard = typeof LinkCardSchema.Type;

export const DocsGuideSchema = Schema.Struct({
  title: Schema.String,
  url: Schema.String,
});

export type DocsGuide = typeof DocsGuideSchema.Type;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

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

const ACCORDION = "px-2 w-full p-0!";
const ACCORDION_TRIGGER =
  "flex py-4 w-full h-full gap-3 items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";
const ACCORDION_DIVIDER = "shrink-0 bg-divider border-none w-full h-divider";

const CRUMB_ITEM =
  "flex gap-1 items-center cursor-pointer whitespace-nowrap tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 underline hover:opacity-hover active:opacity-disabled transition-opacity text-sm text-zinc-400 decoration-zinc-600 hover:text-zinc-200 data-[current=true]:text-zinc-100 data-[current=true]:decoration-transparent";
const CRUMB_CURRENT =
  "flex gap-1 items-center whitespace-nowrap tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 no-underline cursor-default transition-opacity text-sm text-zinc-400 decoration-zinc-600 hover:text-zinc-200 data-[current=true]:text-zinc-100 data-[current=true]:decoration-transparent";
const CRUMB_SEPARATOR = "px-1 rtl:rotate-180 text-zinc-600";

const CARD =
  "group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const Chevron = <M>(h: H<M>) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(
      h.path
        .attr("d", "m9 18 6-6-6-6")
        .attr("stroke", "currentColor")
        .attr("stroke-linecap", "round")
        .attr("stroke-linejoin", "round")
        .attr("stroke-width", "1.5"),
    );

/** HeroUI Breadcrumbs, resting: the trail, its separators and the current crumb. */
export const Breadcrumbs = <M>(
  h: H<M>,
  className: string,
  items: readonly Crumb[],
): View.Content<M, never> =>
  h.nav
    .attr("data-slot", "base")
    .attr("aria-label", "Breadcrumbs")
    .class(className)
    .children(
      h.ol
        .attr("data-slot", "list")
        .class("flex flex-wrap list-none rounded-small")
        .children(
          items.map((item, index) => {
            const isLast = index === items.length - 1;
            return h.li
              .attr("data-slot", "base")
              .attr("href", item.href ?? undefined)
              .class(
                isLast
                  ? "flex items-center"
                  : "flex items-center underline-offset-4",
              )
              .children(
                isLast
                  ? h.span
                      .attr("data-slot", "item")
                      .attr("data-current", "true")
                      .attr("aria-disabled", "true")
                      .attr("role", "link")
                      .attr("aria-current", "page")
                      .class(CRUMB_CURRENT)
                      .children(item.label)
                  : h.a
                      .attr("data-slot", "item")
                      .attr("data-current", undefined)
                      .attr("href", item.href ?? undefined)
                      .class(CRUMB_ITEM)
                      .children(item.label),
                isLast
                  ? null
                  : h.span
                      .attr("data-slot", "separator")
                      .attr("aria-hidden", "true")
                      .class(CRUMB_SEPARATOR)
                      .children(Chevron(h)),
              );
          }),
        ),
    );

/**
 * Marketing-data prose whose paragraphs are separated by blank lines, as the
 * sibling `<p>`s React's `ProseParagraphs` fragment renders.
 */
export const Prose = <M>(
  h: H<M>,
  text: string,
  className: string,
): View.Content<M, never>[] =>
  text
    .split("\n\n")
    .map((paragraph) =>
      h.p.class(`${className} mb-4 last:mb-0`).children(paragraph),
    );

/** HeroUI Table with `removeWrapper`, three columns and the call site's colouring. */
export const ComparisonTable = <M>(
  h: H<M>,
  props: ComparisonTableProps,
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
                h.th
                  .attr("role", "columnheader")
                  .attr("aria-colindex", "1")
                  .class(`${TH} text-zinc-500`)
                  .children(props.columns.feature),
                h.th
                  .attr("role", "columnheader")
                  .attr("aria-colindex", "2")
                  .class(`${TH} text-primary`)
                  .children(props.columns.gaia),
                h.th
                  .attr("role", "columnheader")
                  .attr("aria-colindex", "3")
                  .class(`${TH} text-zinc-400`)
                  .children(props.columns.competitor),
              ),
          ),
        h.tbody
          .attr("role", "rowgroup")
          .class(TBODY)
          .children(
            props.rows.map((row, index) =>
              h.tr
                .key(String(index))
                .attr("role", "row")
                .attr("data-first", index === 0 ? "true" : undefined)
                .attr(
                  "data-last",
                  index === props.rows.length - 1 ? "true" : undefined,
                )
                .attr("data-odd", index % 2 === 1 ? "true" : undefined)
                .class(ROW)
                .children(
                  h.td
                    .attr("role", "rowheader")
                    .class(`${TD_ROWHEADER} font-medium text-zinc-300`)
                    .children(h.span.children(row.feature)),
                  h.td
                    .attr("role", "gridcell")
                    .class(`${TD} text-emerald-400`)
                    .children(h.span.children(row.gaia)),
                  h.td
                    .attr("role", "gridcell")
                    .class(`${TD} text-zinc-400`)
                    .children(h.span.children(row.competitor)),
                ),
            ),
          ),
      ),
  );

const AccordionItem = <M>(
  h: H<M>,
  faq: FaqItem,
  index: number,
  isOpen: boolean,
  press: (question: string) => M,
  idPrefix: string,
): View.Content<M, never> => {
  const triggerId = `${idPrefix}-trigger-${index}`;
  const regionId = `${idPrefix}-region-${index}`;

  return h.div
    .attr("data-open", isOpen ? "true" : undefined)
    .attr("data-slot", "base")
    .attr("aria-label", faq.question)
    .children(
      h.h2
        .attr("data-open", isOpen ? "true" : undefined)
        .attr("data-slot", "heading")
        .children(
          h.button
            .attr("data-open", isOpen ? "true" : undefined)
            .attr("data-slot", "trigger")
            .attr("type", "button")
            .attr("id", triggerId)
            .attr("aria-expanded", isOpen ? "true" : "false")
            .attr("aria-controls", isOpen ? regionId : undefined)
            .class(ACCORDION_TRIGGER)
            .on("click", press(faq.question))
            .children(
              h.div.class("flex-1 flex flex-col text-start").children(
                h.span
                  .attr("data-open", isOpen ? "true" : undefined)
                  .attr("data-slot", "title")
                  .class("text-foreground text-lg font-medium")
                  .children(faq.question),
              ),
              h.span
                .attr("aria-hidden", "true")
                .attr("data-open", isOpen ? "true" : undefined)
                .attr("data-slot", "indicator")
                .class(ACCORDION_INDICATOR)
                .children(Chevron(h)),
            ),
        ),
      h.section.children(
        h.div
          .attr("hidden", isOpen ? undefined : "true")
          .attr("data-open", isOpen ? "true" : undefined)
          .attr("data-slot", "content")
          .attr("id", regionId)
          .attr("role", "region")
          .attr("aria-labelledby", triggerId)
          .class("py-2 text-base text-zinc-400 font-light pb-4")
          .children(faq.answer),
      ),
    );
};

/** The shared light Accordion: first answer open, one open at a time. */
export const FaqAccordion = <M>(
  h: H<M>,
  faqs: readonly FaqItem[],
  openQuestion: string | null,
  press: (question: string) => M,
  idPrefix: string,
): View.Content<M, never> => {
  const rows: View.Content<M, never>[] = [];
  faqs.forEach((faq, index) => {
    rows.push(
      AccordionItem(
        h,
        faq,
        index,
        openQuestion === faq.question,
        press,
        idPrefix,
      ),
    );
    if (index < faqs.length - 1) {
      rows.push(
        h.hr
          .class(ACCORDION_DIVIDER)
          .attr("role", "separator")
          .attr("data-orientation", "horizontal"),
      );
    }
  });

  return h.div
    .class(ACCORDION)
    .attr("data-orientation", "vertical")
    .children(rows);
};

/** `DocsGuidesSection`: nothing when the slug has no mapped guides. */
export const DocsGuides = <M>(
  h: H<M>,
  heading: string,
  guides: readonly DocsGuide[],
): View.Content<M, never> | null =>
  guides.length === 0
    ? null
    : h.section
        .class("mb-16")
        .children(
          h.h2
            .class("mb-6 text-3xl font-semibold text-white")
            .children(heading),
          h.div
            .class("grid gap-4 sm:grid-cols-2")
            .children(
              guides.map((guide) =>
                h.a
                  .key(guide.url)
                  .attr("href", guide.url)
                  .class(CARD)
                  .children(
                    h.h3
                      .class(
                        "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary",
                      )
                      .children(guide.title),
                    h.p
                      .class("text-sm leading-relaxed text-zinc-400")
                      .children("docs.heygaia.io"),
                  ),
              ),
            ),
        );

/** A related-links grid; `columns` is the call site's `sm:grid-cols-*`. */
export const LinkCardGrid = <M>(
  h: H<M>,
  items: readonly LinkCard[],
  columns: 2 | 3,
  titleClass: string,
  descriptionClass: string,
): View.Content<M, never> =>
  h.div
    .class(
      columns === 2 ? "grid gap-4 sm:grid-cols-2" : "grid gap-4 sm:grid-cols-3",
    )
    .children(
      items.map((item) =>
        h.a
          .key(item.href)
          .attr("href", item.href)
          .class(CARD)
          .children(
            h.h3.class(titleClass).children(item.title),
            h.p.class(descriptionClass).children(item.description),
          ),
      ),
    );

/**
 * The "Connect {name} to GAIA" card, rendered only where the marketplace slug
 * verifiably exists.
 */
export const ConnectSection = <M>(
  h: H<M>,
  connect: {
    readonly heading: string;
    readonly description: string;
    readonly href: string;
    readonly label: string;
  },
): View.Content<M, never> =>
  h.section
    .class("mb-16 rounded-3xl bg-zinc-800 p-8")
    .children(
      h.h2
        .class("mb-3 text-2xl font-semibold text-white")
        .children(connect.heading),
      h.p
        .class("mb-6 leading-relaxed text-zinc-400")
        .children(connect.description),
      h.a
        .attr("href", connect.href)
        .class(
          "inline-flex items-center rounded-full bg-primary px-6 py-3 text-sm font-medium text-black transition-opacity hover:opacity-90",
        )
        .children(connect.label),
    );

/** A cross-link trailer: a sentence, then the underlined link it points at. */
export const CrossLink = <M>(
  h: H<M>,
  prefix: string,
  label: string,
  href: string,
): View.Content<M, never> =>
  h.section
    .class("mb-16 border-t border-zinc-800 pt-8")
    .children(
      h.p
        .class("text-sm text-zinc-500")
        .children(
          `${prefix} `,
          h.a
            .attr("href", href)
            .class(
              "text-zinc-400 underline underline-offset-2 hover:text-zinc-200",
            )
            .children(label),
        ),
    );

/** The `h2` every related-links block leads with. */
export const SectionHeading = <M>(
  h: H<M>,
  text: string,
): View.Content<M, never> =>
  h.h2.class("mb-6 text-3xl font-semibold text-white").children(text);

/** An emerald "+"/"✔" bullet list; the muted variant is the competitor's column. */
export const BulletList = <M>(
  h: H<M>,
  items: readonly string[],
  tone: "gaia" | "muted",
): View.Content<M, never> =>
  h.ul.class("space-y-3").children(
    items.map((item, index) =>
      h.li
        .key(String(index))
        .class(
          tone === "gaia"
            ? "flex items-start gap-3 text-zinc-300"
            : "flex items-start gap-3 text-zinc-400",
        )
        .children(
          h.span
            .class(tone === "gaia" ? "mt-1 text-emerald-400" : "mt-1")
            .children("+"),
          h.span.children(item),
        ),
    ),
  );
