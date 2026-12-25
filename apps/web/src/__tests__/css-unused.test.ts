import { globSync, readFileSync, realpathSync } from "node:fs";
import path from "node:path";
import postcss from "postcss";
import { describe, expect, it } from "vitest";

/**
 * Handwritten CSS outlives the markup it styled, and nothing else notices: Tailwind drops
 * its own unused utilities but ships ours as written.
 */
const WEB_DIR = path.resolve(__dirname, "../..");
const SOURCE_DIRS = ["src", "../../libs/shared/ts/src"];
// Markup these packages render themselves, so the class is only in their bundle.
const LIBRARY_STYLES = [
  realpathSync(path.join(WEB_DIR, "node_modules/@heroui/styles")),
  realpathSync(path.join(WEB_DIR, "node_modules/@heroui/react")),
];
const LIBRARY_CLASS = /^(maplibregl|recharts|ProseMirror)-/;
const WORD = /[A-Za-z_][\w-]*/g;

const read = (file: string) =>
  readFileSync(path.resolve(WEB_DIR, file), "utf8");
const words = (text: string) => new Set(text.match(WORD));

const sheets = globSync("src/**/*.css", { cwd: WEB_DIR }).filter(
  (file) => !file.includes("/generated/"),
);
const source = words(
  SOURCE_DIRS.flatMap((dir) =>
    globSync(`${dir}/**/*.{ts,tsx,mdx}`, { cwd: WEB_DIR }),
  )
    .filter((file) => !file.includes("__tests__"))
    .map(read)
    .join("\n"),
);
const library = words(
  LIBRARY_STYLES.flatMap((dir) => globSync(`${dir}/{dist,src}/**/*.{css,js}`))
    .map(read)
    .join("\n"),
);

function unused(roots: postcss.Root[], used: Set<string>, lib: Set<string>) {
  const values: string[] = [];
  const defined = { classes: new Set<string>(), names: new Set<string>() };
  for (const root of roots) {
    root.walkRules((rule) => {
      for (const [, name] of rule.selector.matchAll(/\.([A-Za-z][\w-]*)/g))
        defined.classes.add(name);
    });
    root.walkAtRules("keyframes", (rule) => {
      defined.names.add(rule.params.trim());
    });
    root.walkAtRules("apply", (rule) => {
      values.push(rule.params);
    });
    root.walkDecls((decl) => {
      if (decl.prop.startsWith("--")) defined.names.add(decl.prop);
      values.push(decl.value);
    });
  }
  const inCss = words(values.join("\n"));
  const reads = (name: string) =>
    used.has(name) || inCss.has(name) || lib.has(name);
  // `--color-reddit` is read as `text-reddit`; `--animate-shine` as `animate-shine`.
  const readAsUtility = (token: string) => {
    const name = token.replace(
      /^--(?:color-|animate-|font-|radius-|z-index-|background-image-|inset-shadow-|spacing-)?/,
      "",
    );
    return [...used, ...inCss].some((word) => word.endsWith(`-${name}`));
  };
  return [
    ...[...defined.classes].filter(
      (name) => !reads(name) && !LIBRARY_CLASS.test(name),
    ),
    ...[...defined.names].filter((name) =>
      name.startsWith("--")
        ? !reads(name.slice(2)) && !readAsUtility(name)
        : !reads(name),
    ),
  ].sort();
}

describe("handwritten CSS", () => {
  it("defines only classes, tokens and keyframes something uses", () => {
    const roots = sheets.map((file) => postcss.parse(read(file)));
    expect(unused(roots, source, library)).toEqual([]);
  });

  it("reports what nothing uses", () => {
    const css = `.gone { color: red } .kept { color: var(--ink) }
      :root { --ink: #000; --lost: #fff } @keyframes nowhere { to { top: 0 } }`;
    expect(unused([postcss.parse(css)], new Set(["kept"]), new Set())).toEqual([
      "--lost",
      "gone",
      "nowhere",
    ]);
  });

  it("keeps a token only the component library reads", () => {
    const css = ":root { --tooltip-delay: 0ms }";
    expect(unused([postcss.parse(css)], new Set(), library)).toEqual([]);
  });
});
