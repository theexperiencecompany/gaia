import postcss, { type Root } from "postcss";
import { beforeAll, describe, expect, it } from "vitest";
import { LIGHT_PALETTE, themeTokens } from "@/config/theme/palette";
import { contrastRatio } from "@/lib/theme/contrast";
import {
  compileSheet,
  resolvedDeclarations,
  rootTokens,
  SHEETS,
} from "../../scripts/theme-css.mjs";

const { surfaces, ink } = LIGHT_PALETTE;
const TOKENS = new Set(themeTokens(LIGHT_PALETTE).map((t) => t.token));

const COMPILE_TIMEOUT_MS = 60_000;

/** What a sheet paints in dark, with every variable replaced by its value. */
function darkDeclarations(base: Root, sheet: Root): string[] {
  return resolvedDeclarations(sheet, rootTokens([base, sheet], "dark"));
}

/** The same sheet as if the palette did not exist: each split token read straight from its Tailwind colour. */
function withoutPalette(sheet: Root): Root {
  const copy = sheet.clone();
  copy.walkDecls((decl) => {
    if (TOKENS.has(decl.prop)) {
      decl.remove();
      return;
    }
    for (const { token, color } of themeTokens(LIGHT_PALETTE)) {
      decl.value = decl.value.replaceAll(
        `var(${token})`,
        `var(--color-${color})`,
      );
    }
  });
  return copy;
}

describe("the palette never changes dark", () => {
  const sheets = new Map<string, Root>();

  beforeAll(async () => {
    const compiled = await Promise.all(SHEETS.map(compileSheet));
    SHEETS.forEach((name, i) => {
      sheets.set(name, compiled[i]);
    });
  }, COMPILE_TIMEOUT_MS);

  const sheet = (name: string): Root => {
    const root = sheets.get(name);
    if (!root) throw new Error(`${name}.css did not compile`);
    return root;
  };

  it.each(SHEETS)("%s.css paints the same dark colours", (name) => {
    const base = sheet("base");
    const expected = darkDeclarations(
      withoutPalette(base),
      withoutPalette(sheet(name)),
    );
    expect(expected.length).toBeGreaterThan(500);
    expect(darkDeclarations(base, sheet(name))).toEqual(expected);
  });

  it("fails when a dark value is edited", () => {
    const broken = sheet("base").clone();
    broken.walkRules(/\.dark/, (rule) => {
      rule.walkDecls("--background-color-zinc-800", (decl) => {
        decl.value = "#2a2a2e";
      });
    });
    const app = sheet("app");
    expect(darkDeclarations(broken, app)).not.toEqual(
      darkDeclarations(sheet("base"), app),
    );
  });

  it("gives every split colour both a dark and a light value", () => {
    const scopes = new Map<string, Set<string>>();
    sheet("base").walkRules(/^\.(dark|light)\b/, (rule) => {
      rule.walkDecls(/^--/, (decl) => {
        const theme = rule.selector.startsWith(".dark") ? "dark" : "light";
        scopes.set(decl.prop, (scopes.get(decl.prop) ?? new Set()).add(theme));
      });
    });
    const oneSided = [...TOKENS].filter((t) => scopes.get(t)?.size !== 2);
    expect(oneSided).toEqual([]);
  });
});

describe("the light palette", () => {
  const READABLE = 4.5;
  const VISIBLE_STEP = 1.05;
  const BODY_INK = ["white", "zinc-100", "zinc-200", "zinc-300", "zinc-400"];
  const CARDS = ["primary-bg", "secondary-bg", "zinc-900", "zinc-800"];

  it.each(
    [...BODY_INK, "zinc-500", "accent", "success", "warning", "danger"].flatMap(
      (text) => CARDS.map((card) => [text, card]),
    ),
  )("%s text is readable on %s", (text, card) => {
    expect(contrastRatio(ink[text], surfaces[card])).toBeGreaterThanOrEqual(
      READABLE,
    );
  });

  it.each([
    ["primary-bg", "zinc-900"],
    ["primary-bg", "zinc-800"],
    ["zinc-800", "zinc-900"],
    ["zinc-800", "zinc-700"],
    ["zinc-700", "zinc-600"],
    ["primary-bg", "secondary-bg"],
  ])("%s and %s read as two layers", (lower, upper) => {
    expect(
      contrastRatio(surfaces[lower], surfaces[upper]),
    ).toBeGreaterThanOrEqual(VISIBLE_STEP);
  });
});

describe("resolvedDeclarations", () => {
  it("sees through a chain of variables", () => {
    const root = postcss.parse(
      ".dark { --a: var(--b); --b: #111; } .x { color: var(--a); }",
    );
    expect(resolvedDeclarations(root, rootTokens([root], "dark"))).toEqual([
      " | .x | color: #111",
    ]);
  });
});
