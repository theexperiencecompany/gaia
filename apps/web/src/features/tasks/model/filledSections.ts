import type { RootContent } from "mdast";
import remarkParse from "remark-parse";
import { unified } from "unified";

const parser = unified().use(remarkParse);

const isComment = (node: RootContent) =>
  node.type === "html" && node.value.startsWith("<!--");

/** GAIA's notes without the headings it has written nothing under yet; "" when none has anything. */
export function filledSections(markdown: string): string {
  const shown: RootContent[] = [];
  for (const node of parser.parse(markdown).children.toReversed()) {
    const next = shown[0];
    const isEmptyHeading =
      node.type === "heading" &&
      (!next || (next.type === "heading" && next.depth <= node.depth));
    if (!isComment(node) && !isEmptyHeading) shown.unshift(node);
  }
  return shown
    .map((node) =>
      markdown.slice(node.position?.start.offset, node.position?.end.offset),
    )
    .join("\n\n");
}
