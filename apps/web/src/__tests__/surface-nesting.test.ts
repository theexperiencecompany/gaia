import { readFileSync } from "node:fs";
import path from "node:path";
import postcss, { type AtRule, type Rule } from "postcss";
import { describe, expect, it } from "vitest";

const read = (file: string) =>
  postcss.parse(readFileSync(path.resolve(__dirname, file), "utf8"));
const colors = read("../../../../libs/shared/ts/src/styles/colors.css");
const layer = read("../app/styles/surfaces.css").first?.next() as AtRule;

const declarations = (rule: Rule) =>
  Object.fromEntries(
    rule.nodes.flatMap((node) =>
      node.type === "decl" ? [[node.prop, node.value]] : [],
    ),
  );

/** One entry per depth: the surfaces listed there, and what a surface on them is drawn in. */
const levels: { surfaces: string; here: string }[] = [];
const descend = (rule: Rule) => {
  const child = rule.nodes.find(
    (node): node is Rule => node.type === "rule" && node.selector === "> *",
  );
  if (!child) return;
  levels.push({
    surfaces: rule.selector,
    here: declarations(child)["--here"],
  });
  for (const node of rule.nodes)
    if (node.type === "rule" && node !== child) descend(node);
};
const rules = layer.nodes?.filter((n): n is Rule => n.type === "rule") ?? [];
for (const rule of rules) descend(rule);
const restated = rules.find((r) => r.selector === `${levels[0].surfaces} > *`);

/** The roles light draws as its one sheet: every one of them can hold another surface. */
const light = new Map<string, string>();
colors.walkDecls(/^--color-/, (decl) => {
  const value = decl.value.match(/^light-dark\((#\w+),/)?.[1];
  if (value) light.set(decl.prop.replace("--color-", ""), value);
});
const SURFACES = [...light].flatMap(([name, value]) =>
  value === light.get("panel") ? [name] : [],
);

describe("a surface is never the shade of what it sits on", () => {
  it("alternates at every depth, in both themes, from the colour table's own sheets", () => {
    const odd = "light-dark(var(--sheet-page), var(--dark-odd))";
    const even = "light-dark(var(--sheet), var(--dark-even))";
    expect(levels.map((level) => level.here)).toEqual([
      odd,
      even,
      odd,
      even,
      odd,
      even,
    ]);
    expect(new Set(levels.map((level) => level.surfaces)).size).toBe(1);
  });

  it.each(["sidebar", "input", "glass", ...SURFACES])(
    "bg-%s decides the shade of what sits on it",
    (name) => {
      expect(levels[0].surfaces).toMatch(`.bg-${name},`);
    },
  );

  it.each(["sidebar", ...SURFACES])(
    "bg-%s takes the shade of its level",
    (name) => {
      expect(restated && declarations(restated)[`--color-${name}`]).toMatch(
        "var(--here)",
      );
    },
  );
});
