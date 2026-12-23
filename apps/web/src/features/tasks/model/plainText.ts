import type { Nodes } from "mdast";
import { toString as textOf } from "mdast-util-to-string";
import remarkParse from "remark-parse";
import { unified } from "unified";

const parser = unified().use(remarkParse);

const HOLDS_BLOCKS = new Set(["root", "list", "listItem", "blockquote"]);

function blocksOf(node: Nodes): string[] {
  return HOLDS_BLOCKS.has(node.type) && "children" in node
    ? node.children.flatMap(blocksOf)
    : [textOf(node)];
}

/** What GAIA wrote in markdown as one line of plain words, for a row it has to fit. */
export function plainText(markdown: string): string {
  return blocksOf(parser.parse(markdown))
    .map((block) => block.replace(/\s+/g, " ").trim())
    .filter(Boolean)
    .join(" ");
}
