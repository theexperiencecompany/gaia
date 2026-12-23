import type { Nodes, Root } from "mdast";
import { visit } from "unist-util-visit";
import { describe, expect, it } from "vitest";
import { parseMessage } from "./parse";

function links(tree: Root): string[] {
  const found: string[] = [];
  visit(tree, "link", ({ url }) => {
    found.push(url);
  });
  return found;
}

const types = (tree: Root): string[] => {
  const found: string[] = [];
  visit(tree, (node: Nodes) => {
    found.push(node.type);
  });
  return found;
};

describe("parseMessage links", () => {
  it.each([
    [
      "a bare address, without the full stop after it",
      "See https://heygaia.io/pricing.",
      "https://heygaia.io/pricing",
    ],
    ["a www address", "Go to www.heygaia.io now", "http://www.heygaia.io"],
    ["an email address", "Mail team@heygaia.io", "mailto:team@heygaia.io"],
    [
      "a named link",
      "[Docs](https://docs.heygaia.io)",
      "https://docs.heygaia.io",
    ],
    [
      "a link in bold",
      "**[Docs](https://docs.heygaia.io)**",
      "https://docs.heygaia.io",
    ],
    [
      "brackets in the address",
      "[Mars](https://en.wikipedia.org/wiki/Mars_(planet))",
      "https://en.wikipedia.org/wiki/Mars_(planet)",
    ],
    [
      "a link in a table cell",
      "| a |\n| - |\n| [Docs](https://docs.heygaia.io) |",
      "https://docs.heygaia.io",
    ],
    [
      "a reference link",
      "[Docs][1]\n\n[1]: https://docs.heygaia.io",
      "https://docs.heygaia.io",
    ],
  ])("finds %s", (_, content, url) => {
    expect(links(parseMessage(content))).toEqual([url]);
  });

  it("leaves an address in code as code", () => {
    expect(links(parseMessage("`https://heygaia.io`"))).toEqual([]);
  });
});

describe("parseMessage", () => {
  it("reads a dollar amount as text and $$ as math", () => {
    expect(types(parseMessage("$5 and $8"))).not.toContain("inlineMath");
    expect(types(parseMessage("$$x^2$$"))).toContain("inlineMath");
  });

  it("closes bold that is still arriving, only while streaming", () => {
    expect(types(parseMessage("This is **imp", true))).toContain("strong");
    expect(types(parseMessage("This is **imp"))).not.toContain("strong");
  });
});
