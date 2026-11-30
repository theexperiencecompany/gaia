import {
  MARKETPLACE_CATEGORIES,
  type MarketplaceH,
  MarketplaceMessage,
  type MarketplaceModel,
  SORT_OPTIONS,
} from "./marketplace.types";
import {
  CHIP_CONTENT,
  CHIP_FLAT,
  CHIP_SOLID,
  CHIPS,
  CONTROLS,
  FILTERS,
  FILTERS_ROW,
  HEADER,
  HEADER_COPY,
  HEADER_TITLE,
  INPUT_BASE,
  INPUT_FIELD,
  INPUT_INNER_WRAPPER,
  INPUT_MAIN_WRAPPER,
  INPUT_WRAPPER,
  NATIVE_SELECT,
  SELECT_BASE,
  SELECT_ICON,
  SELECT_INNER_WRAPPER,
  SELECT_MAIN_WRAPPER,
  SELECT_TRIGGER,
  SELECT_VALUE,
} from "./marketplaceClasses";
import { CHEVRON_DOWN_PATH } from "./marketplaceIcons";
import { glyph } from "./marketplacePageIcons";

/** HeroUI's `ChevronDownIcon` inside the Select trigger. */
const selectorChevron = (h: MarketplaceH) =>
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
    .attr("data-slot", "selectorIcon")
    .attr("data-open", "false")
    .class(SELECT_ICON)
    .children(h.path.attr("d", CHEVRON_DOWN_PATH));

export const header = (h: MarketplaceH) =>
  h.div
    .class(HEADER)
    .children(
      h.h1.class(HEADER_TITLE).children("Integration Marketplace"),
      h.p
        .class(HEADER_COPY)
        .children(
          "GAIA's integration marketplace is the catalogue of tools GAIA can connect to. It combines native integrations such as Gmail, Slack, Notion, GitHub, and Google Calendar with community-built MCP servers that extend the assistant to other services. Each listing explains what the integration exposes and how to connect it to your account. Use the search field to find a tool by name, filter by category, and sort by popularity, recency, or name. The directory below lists the integrations alphabetically, with further pages linked at the bottom, so you can jump straight to a detail page. If a tool is missing, MCP is the extension path: build the server, publish it, and it can appear here for other users.",
        ),
    );

const categoryChip = (
  h: MarketplaceH,
  category: { readonly key: string; readonly label: string },
  selected: boolean,
) =>
  h.div
    .key(category.key)
    .attr("role", "button")
    .attr("tabindex", "0")
    .attr("aria-pressed", selected ? "true" : "false")
    .class(selected ? CHIP_SOLID : CHIP_FLAT)
    .on("click", MarketplaceMessage.PressedCategory({ category: category.key }))
    .on("keydown", ({ key }) =>
      key === "Enter" || key === " "
        ? MarketplaceMessage.PressedCategory({ category: category.key })
        : undefined,
    )
    .children(h.span.class(CHIP_CONTENT).children(category.label));

const sortValue = (sort: MarketplaceModel["sort"]): string =>
  SORT_OPTIONS.find((option) => option.key === sort)?.label ?? "Most Popular";

const sortSelect = (h: MarketplaceH, model: MarketplaceModel) =>
  h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-has-value", "true")
    .attr("data-has-label", "false")
    .attr("data-has-helper", "false")
    .attr("data-has-end-content", "false")
    .attr("data-invalid", "false")
    .attr("data-has-label-outside", "false")
    .class(SELECT_BASE)
    .children(
      h.div
        .attr("data-slot", "mainWrapper")
        .class(SELECT_MAIN_WRAPPER)
        .children(
          h.button
            .attr("data-slot", "trigger")
            .attr("data-open", "false")
            .attr("data-disabled", "false")
            .attr("data-focus", "false")
            .attr("data-pressed", "false")
            .attr("data-focus-visible", "false")
            .attr("data-hover", "false")
            .attr("aria-expanded", "false")
            .attr("aria-haspopup", "listbox")
            .attr("type", "button")
            .attr("tabindex", "0")
            .class(SELECT_TRIGGER)
            .children(
              h.div
                .attr("data-slot", "inner-wrapper")
                .class(SELECT_INNER_WRAPPER)
                .children(
                  h.span
                    .attr("data-slot", "value")
                    .class(SELECT_VALUE)
                    .children(sortValue(model.sort)),
                ),
              selectorChevron(h),
            ),
        ),
      h.select
        .attr("data-slot", "nativeSelect")
        .attr("aria-label", "Sort by")
        .value(model.sort)
        .class(NATIVE_SELECT)
        .on("change", ({ value: next }) =>
          MarketplaceMessage.SelectedSort({
            sort: next === "recent" || next === "name" ? next : "popular",
          }),
        )
        .children(
          SORT_OPTIONS.map((option) =>
            h.option
              .key(option.key)
              .attr("value", option.key)
              .children(option.label),
          ),
        ),
    );

const searchField = (h: MarketplaceH, model: MarketplaceModel) =>
  h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-focus-within", "false")
    .attr("data-focus-visible", "false")
    .attr("data-readonly", "false")
    .attr("data-focus", "false")
    .attr("data-hover", "false")
    .attr("data-required", "false")
    .attr("data-invalid", "false")
    .attr("data-disabled", "false")
    .attr("data-has-elements", "false")
    .attr("data-has-helper", "false")
    .attr("data-has-label", "false")
    .attr("data-has-value", "true")
    .attr("data-hidden", "false")
    .class(INPUT_BASE)
    .children(
      h.div
        .attr("data-slot", "main-wrapper")
        .class(INPUT_MAIN_WRAPPER)
        .children(
          h.div
            .attr("data-slot", "input-wrapper")
            .attr("data-hover", "false")
            .attr("data-focus-visible", "false")
            .attr("data-focus", "false")
            .class(INPUT_WRAPPER)
            .style({ cursor: "text" })
            .children(
              h.div
                .attr("data-slot", "inner-wrapper")
                .class(INPUT_INNER_WRAPPER)
                .children(
                  glyph(h, "SearchIcon", 24, "text-zinc-400"),
                  h.input
                    .attr("data-slot", "input")
                    .attr("data-filled", "false")
                    .attr("data-filled-within", "false")
                    .attr("data-has-start-content", "true")
                    .attr("data-has-end-content", "false")
                    .attr("data-type", "search")
                    .attr("aria-readonly", "false")
                    .attr("type", "search")
                    .attr("placeholder", "Search integrations...")
                    .value(model.search)
                    .class(INPUT_FIELD)
                    .on("input", ({ value }) =>
                      MarketplaceMessage.UpdatedSearchQuery({ query: value }),
                    ),
                ),
            ),
        ),
    );

export const filters = (h: MarketplaceH, model: MarketplaceModel) =>
  h.div
    .class(FILTERS)
    .children(
      h.div
        .class(FILTERS_ROW)
        .children(
          h.div
            .class(CHIPS)
            .children(
              MARKETPLACE_CATEGORIES.map((category) =>
                categoryChip(h, category, model.category === category.key),
              ),
            ),
          h.div
            .class(CONTROLS)
            .children(sortSelect(h, model), searchField(h, model)),
        ),
    );
