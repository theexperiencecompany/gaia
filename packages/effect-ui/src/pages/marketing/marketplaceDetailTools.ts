import type { View } from "@effect/ui";
import { Markdown, MarkdownParser } from "@effect/ui/html";
import type {
  MarketplaceDetailH,
  MarketplaceDetailMessageType,
  MarketplaceDetailModel,
  PublicIntegration,
} from "./marketplaceDetail.types";
import { MarketplaceDetailMessage } from "./marketplaceDetail.types";
import {
  TOOL_CARD,
  TOOL_CLAMP_CHARS,
  TOOL_DESCRIPTION_BASE,
  TOOL_NAME,
  TOOL_TOGGLE,
  TOOLS_BODY,
  TOOLS_CARD,
  TOOLS_EMPTY,
  TOOLS_EMPTY_COPY,
  TOOLS_EMPTY_ICON,
  TOOLS_GRID,
  TOOLS_HEADER,
  TOOLS_SCROLL,
} from "./marketplaceDetailClasses";
import { displayToolDescription, displayToolName } from "./marketplaceToolCopy";
import { glyph } from "./marketplaceUi";

const toolMarkdownViews = <M>(): Partial<Markdown.Views<M>> => ({
  Paragraph: (h, _paragraph, content) =>
    h.p.class("mb-2 last:mb-0").children(content),
  InlineCode: (h, code) =>
    h.code.class("font-mono text-zinc-300").children(code.value),
  CodeBlock: (h, block) =>
    h.pre
      .class("mb-2 whitespace-pre-wrap last:mb-0")
      .children(h.code.class("font-mono text-zinc-300").children(block.value)),
  List: (h, list, items) =>
    (list.isOrdered ? h.ol : h.ul)
      .class(
        list.isOrdered
          ? "mb-2 list-decimal pl-4 last:mb-0"
          : "mb-2 list-disc pl-4 last:mb-0",
      )
      .children(items),
  ListItem: (h, _item, blocks) => h.li.children(blocks),
  Heading: (h, _heading, content) =>
    h.p.class("mb-2 font-medium text-zinc-300 last:mb-0").children(content),
  // `unwrapDisallowed` keeps a link's text and drops the anchor.
  Link: (h, _link, content) => h.span.children(content),
  Image: (h, image) => h.span.children(image.alt),
  Strong: (h, _strong, content) => h.strong.children(content),
  Emphasis: (h, _emphasis, content) => h.em.children(content),
  HardBreak: (h) => h.br,
});

/** `ToolDescription`: markdown restricted to prose elements. */
export const ToolDescription = (h: MarketplaceDetailH, markdown: string) =>
  Markdown.viewBlocks(h, MarkdownParser.parseMarkdown(markdown), {
    views: toolMarkdownViews(),
  });

const ToolCardView = (
  h: MarketplaceDetailH,
  tool: {
    readonly name: string;
    readonly description?: string | null | undefined;
  },
  integrationName: string,
  expanded: boolean,
): View.Content<MarketplaceDetailMessageType, never> => {
  const label = displayToolName(tool.name, integrationName);
  const description = tool.description ?? null;
  const copy =
    description === null
      ? null
      : displayToolDescription(description, integrationName);
  const clamped =
    copy === null
      ? false
      : copy.length > TOOL_CLAMP_CHARS && copy.includes("\n") === false;

  return h.div
    .key(tool.name)
    .class(TOOL_CARD)
    .children(
      h.p.class(TOOL_NAME).children(label),
      copy === null
        ? null
        : [
            h.div
              .class(
                expanded
                  ? TOOL_DESCRIPTION_BASE
                  : `${TOOL_DESCRIPTION_BASE} line-clamp-2`,
              )
              .children(ToolDescription(h, copy)),
            clamped || expanded
              ? h.button
                  .attr("type", "button")
                  .attr("tabindex", "0")
                  .attr("data-react-aria-pressable", "true")
                  .class(TOOL_TOGGLE)
                  .on(
                    "click",
                    MarketplaceDetailMessage.ToggledTool({ name: tool.name }),
                  )
                  .children(expanded ? "View less" : "View more")
              : null,
          ],
    );
};

export const integrationToolsCard = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  model: MarketplaceDetailModel,
): View.Content<MarketplaceDetailMessageType, never> => {
  const tools = integration.tools;
  const hasTools = tools.length > 0;

  return h.div
    .class(TOOLS_CARD)
    .attr("tabindex", "-1")
    .children(
      hasTools
        ? h.div
            .class(TOOLS_HEADER)
            .children(
              h.h2
                .class("text-lg font-normal")
                .children(`Available Tools (${integration.toolCount})`),
            )
        : null,
      h.div.class(TOOLS_BODY).children(
        hasTools
          ? h.div
              .class(TOOLS_SCROLL)
              .attr("data-orientation", "vertical")
              .style({ "--scroll-shadow-size": "40px" })
              .children(
                h.div
                  .class(TOOLS_GRID)
                  .children(
                    tools.map((tool) =>
                      ToolCardView(
                        h,
                        tool,
                        integration.name,
                        model.expandedTools.includes(tool.name),
                      ),
                    ),
                  ),
              )
          : h.div
              .class(TOOLS_EMPTY)
              .children(
                glyph(h, "PackageOpenIcon", 48, TOOLS_EMPTY_ICON),
                h.p
                  .class(TOOLS_EMPTY_COPY)
                  .children(
                    "This integration might not have tools available yet because no one has connected to it, or the tools haven't been synced. Try refreshing the page.",
                  ),
              ),
      ),
    );
};
