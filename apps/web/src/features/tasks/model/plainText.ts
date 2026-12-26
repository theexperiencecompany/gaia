import type { Nodes } from "mdast";
import { toString as textOf } from "mdast-util-to-string";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import { unified } from "unified";

const parser = unified().use(remarkParse);
/** Reads tables too, as the renderer does; without it one passes for a paragraph. */
const tableParser = unified().use(remarkParse).use(remarkGfm);

const HOLDS_BLOCKS = new Set(["root", "list", "listItem", "blockquote"]);

function blocksOf(node: Nodes): string[] {
  return HOLDS_BLOCKS.has(node.type) && "children" in node
    ? node.children.flatMap(blocksOf)
    : [textOf(node)];
}

/** What GAIA wrote in markdown as one line of plain words, for a row it has to fit. */
export function plainText(markdown: string): string {
  return blocksOf(parser.parse(markdown))
    .flatMap((block) => block.replace(/\s+/g, " ").trim() || [])
    .join(" ");
}

/** Whether markdown is one paragraph and nothing else, so it can be read as a line. */
export function isOneParagraph(markdown: string): boolean {
  const { children } = tableParser.parse(markdown);
  return children.length === 1 && children[0].type === "paragraph";
}
