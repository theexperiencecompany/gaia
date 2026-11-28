import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * HeroUI `Breadcrumbs` / `BreadcrumbItem` at rest, shared by the marketing
 * detail pages.
 *
 * The class strings are `breadcrumbs()` and `breadcrumbItem()` from
 * @heroui/theme after tailwind-merge, with the call sites' `itemClasses`:
 * `PageBreadcrumbs` passes one item/separator style for every crumb, and the
 * last crumb is the current one (no href, `aria-current="page"`).
 */

export const BreadcrumbSchema = Schema.Struct({
  label: Schema.String,
  href: Schema.optional(Schema.NullOr(Schema.String)),
});

export type Breadcrumb = typeof BreadcrumbSchema.Type;

const ITEM_CLASSES = {
  item: "text-sm text-zinc-400 decoration-zinc-600 hover:text-zinc-200 data-[current=true]:text-zinc-100 data-[current=true]:decoration-transparent",
  separator: "text-zinc-600",
};

const LIST = "flex flex-wrap list-none rounded-small";
const ITEM_BASE = "flex items-center underline-offset-4";
const ITEM = `flex gap-1 items-center cursor-pointer whitespace-nowrap tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 underline hover:opacity-hover active:opacity-disabled transition-opacity ${ITEM_CLASSES.item}`;
// `underline="always"` sets `underline` even on the current crumb, then
// breadcrumbItem's isCurrent branch adds `no-underline`; tailwind-merge keeps
// the later token, so the current crumb is not underlined.
const ITEM_CURRENT = `flex gap-1 items-center whitespace-nowrap tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 no-underline cursor-default transition-opacity ${ITEM_CLASSES.item}`;
const SEPARATOR = `px-1 rtl:rotate-180 ${ITEM_CLASSES.separator}`;

/** `ChevronRightIcon` from @heroui/shared-icons, the Breadcrumbs default separator. */
const separator = <M>(h: H<M>) =>
  h.span
    .attr("data-slot", "separator")
    .attr("aria-hidden", "true")
    .class(SEPARATOR)
    .children(
      h.svg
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
        .attr("width", "1em")
        .children(h.path.attr("d", "m9 18 6-6-6-6")),
    );

export const heroBreadcrumbs = <M>(
  h: H<M>,
  items: readonly Breadcrumb[],
  className: string,
): View.Content<M, never> =>
  h.nav
    .attr("aria-label", "Breadcrumbs")
    .attr("data-slot", "base")
    .class(className)
    .children(
      h.ol
        .attr("data-slot", "list")
        .class(LIST)
        .children(
          items.map((crumb, index) => {
            const isLast = index === items.length - 1;
            const href = crumb.href ?? undefined;

            const item = isLast
              ? h.span
                  .attr("data-focus", "false")
                  .attr("data-focus-visible", "false")
                  .attr("data-current", "true")
                  .attr("aria-current", "page")
                  .attr("data-slot", "item")
                  .class(ITEM_CURRENT)
                  .children(crumb.label)
              : href === undefined
                ? h.span
                    .attr("data-focus", "false")
                    .attr("data-focus-visible", "false")
                    .attr("data-current", "false")
                    .attr("data-slot", "item")
                    .class(ITEM)
                    .children(crumb.label)
                : h.a
                    .attr("href", href)
                    .attr("data-focus", "false")
                    .attr("data-focus-visible", "false")
                    .attr("data-current", "false")
                    .attr("data-slot", "item")
                    .class(ITEM)
                    .children(crumb.label);

            // React passes each item's href down to the wrapper <li> too.
            const base = h.li
              .key(crumb.label)
              .attr("data-slot", "base")
              .class(isLast ? "flex items-center" : ITEM_BASE);

            return (
              href === undefined || isLast ? base : base.attr("href", href)
            ).children(item, isLast ? null : separator(h));
          }),
        ),
    );
