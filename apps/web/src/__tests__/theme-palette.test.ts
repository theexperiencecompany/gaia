import { globSync, readFileSync } from "node:fs";
import path from "node:path";
import postcss, { type Root, type Rule } from "postcss";
import colors from "tailwindcss/colors";
import { beforeAll, describe, expect, it } from "vitest";
import {
  LIGHT_PALETTE,
  SAME_IN_BOTH_THEMES,
  SOLID_IN_LIGHT,
  themeTokens,
} from "@/config/theme/palette";
import { contrastRatio, lightness, oklchToHex } from "@/lib/theme/contrast";
import {
  compileSheet,
  resolvedDeclarations,
  rootTokens,
  SHEETS,
} from "../../scripts/theme-css.mjs";

const { surfaces, ink } = LIGHT_PALETTE;
const TOKENS = new Set(themeTokens(LIGHT_PALETTE).map((t) => t.token));

const COMPILE_TIMEOUT_MS = 60_000;

/** A rule under .light never applies in dark, so it cannot change it. */
function withoutLightRules(sheet: Root): Root {
  const copy = sheet.clone();
  copy.walkRules((rule) => {
    if (rule.selectors.every((s) => s.startsWith(".light "))) rule.remove();
  });
  return copy;
}

/** What a sheet paints in dark, with every variable replaced by its value. */
function darkDeclarations(base: Root, sheet: Root): string[] {
  return resolvedDeclarations(
    withoutLightRules(sheet),
    rootTokens([base, sheet], "dark"),
  );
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

  it("keeps solid white as paper, inside a light area and on its own edge", () => {
    // The PDF export's page is one element with both classes; it once printed black.
    const paper = new Map<string, string>();
    sheet("base").walkRules(/bg-white/, (rule) => {
      rule.walkDecls("background-color", (decl) => {
        for (const selector of rule.selectors) paper.set(selector, decl.value);
      });
    });
    expect(paper.get(".light .bg-white")).toBe("#ffffff");
    expect(paper.get(".light.bg-white")).toBe("#ffffff");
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

/** The grey a utility paints with no theme value: `color: var(--color-zinc-700)` is text-color zinc-700. */
const PAINTED_BY: Record<string, string> = {
  "background-color": "background-color",
  color: "text-color",
  "caret-color": "caret-color",
  "text-decoration-color": "text-decoration-color",
  "outline-color": "outline-color",
  "--tw-ring-color": "ring-color",
  fill: "fill",
  stroke: "stroke",
};

function unthemedGreys(root: Root): string[] {
  const found = new Set<string>();
  root.walkDecls((decl) => {
    const namespace = decl.prop.startsWith("border")
      ? "border-color"
      : PAINTED_BY[decl.prop];
    if (!namespace) return;
    for (const [, color] of decl.value.matchAll(
      /var\(--color-((?:zinc|gray)-\d+|white)\b/g,
    )) {
      if (!SAME_IN_BOTH_THEMES[namespace]?.includes(color))
        found.add(`${namespace} ${color}`);
    }
  });
  return [...found].sort();
}

describe("no grey is forgotten", () => {
  it.each(SHEETS)(
    "%s.css paints only greys with a light value",
    async (name) => {
      expect(unthemedGreys(await compileSheet(name))).toEqual([]);
    },
    COMPILE_TIMEOUT_MS,
  );

  it("reads a colour that has a light value only through its themed variable", () => {
    const themed = new Set(themeTokens(LIGHT_PALETTE).map((t) => t.color));
    // The accent is one blue on fills and rings in both themes; only its text differs.
    themed.delete("accent");
    // So do the coloured fills: the hue shades only change as text and as deep wells.
    const isHueFill = (color: string) =>
      /-(300|400|500)$/.test(color) && !/^(zinc|gray)-/.test(color);
    const web = path.resolve(__dirname, "../..");
    const direct = globSync("src/**/*.{css,ts,tsx}", { cwd: web })
      .filter((file) => !/generated\/|__tests__/.test(file))
      .flatMap((file) =>
        [
          ...readFileSync(path.join(web, file), "utf8").matchAll(
            /var\(--color-([\w-]+)\)/g,
          ),
        ]
          .filter(([, color]) => themed.has(color) && !isHueFill(color))
          .map(([read]) => `${file}: ${read}`),
      );
    expect(direct).toEqual([]);
  });

  it("names a grey that has none", () => {
    const css = ".text-zinc-650 { color: var(--color-zinc-650); }";
    expect(unthemedGreys(postcss.parse(css))).toEqual(["text-color zinc-650"]);
  });
});

describe("the light palette", () => {
  const READABLE = 4.5;
  /** Lightness, 0 to 1: under this two layers read as one. */
  const VISIBLE_STEP = 0.02;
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

  const HUE_INKS = themeTokens(LIGHT_PALETTE).filter(
    (t) =>
      /^--text-color-(?!zinc|gray)[a-z]+-[345]00$/.test(t.token) &&
      t.light.startsWith("var("),
  );

  const TAILWIND = new Map<string, string>(
    Object.entries(colors).flatMap(([hue, scale]) =>
      typeof scale === "string"
        ? []
        : Object.entries(scale).map(
            ([step, value]) => [`${hue}-${step}`, value] as const,
          ),
    ),
  );

  it("knows the hue of every status text", () => {
    expect(HUE_INKS.length).toBeGreaterThan(40);
  });

  it.each(HUE_INKS)("$token is readable on every card", ({ light }) => {
    const name = light.slice("var(--color-".length, -1);
    const text = oklchToHex(TAILWIND.get(name) ?? name);
    for (const card of CARDS)
      expect(contrastRatio(text, surfaces[card])).toBeGreaterThanOrEqual(
        READABLE,
      );
  });

  it.each([
    ["the page", "primary-bg", "the sidebar", "secondary-bg"],
    ["the page", "primary-bg", "a card", "zinc-800"],
    ["the page", "primary-bg", "a panel", "zinc-900"],
    ["a card", "zinc-800", "a button", "zinc-700"],
    ["a button", "zinc-700", "its hover", "zinc-600"],
  ])("%s (%s) and %s (%s) can be told apart", (_a, under, _b, over) => {
    expect(
      lightness(surfaces[under]) - lightness(surfaces[over]),
    ).toBeGreaterThanOrEqual(VISIBLE_STEP);
  });

  it("paints every see-through grey the app uses solid, so none fades into white", () => {
    const web = path.resolve(__dirname, "../..");
    const faint = globSync("src/**/*.tsx", { cwd: web })
      .filter((file) => !file.includes("__tests__"))
      .flatMap((file) => [
        ...readFileSync(path.join(web, file), "utf8").matchAll(
          /(?<![:\w-])bg-(zinc-[89]00)\/(\d+)/g,
        ),
      ])
      .filter(
        ([, shade, step]) =>
          Number(step) >= 40 && !SOLID_IN_LIGHT[shade].includes(Number(step)),
      )
      .map(([used]) => used);
    expect(faint).toEqual([]);
  });

  it("keeps an icon bright beside its darker text, in a chip, a button or a coloured line", async () => {
    const inks = new Map<string, string>();
    (await compileSheet("base")).walkDecls("--icon-ink", (decl) => {
      inks.set((decl.parent as Rule).selector, decl.value);
    });
    const inkOf = (part: string) =>
      [...inks].find(([selector]) => selector.includes(part))?.[1];
    expect(inkOf(".chip--soft.chip--warning")).toBe("var(--color-warning)");
    expect(inkOf(".button--danger-soft")).toBe("var(--color-danger)");
    expect(inkOf('text-accent"]')).toBe("var(--color-accent)");
    expect(inkOf('text-emerald-400"]')).toBe("var(--color-emerald-500)");
  });
});

describe("HeroUI's own greys follow the palette", () => {
  it.each([
    ["--default", "--background-color-zinc-700"],
    ["--surface-tertiary", "--background-color-zinc-800"],
  ])(
    "%s is one of our greys, not HeroUI's own",
    async (token, grey) => {
      const light = rootTokens([await compileSheet("base")], "light");
      expect(light.get(token)).toBe(`var(${grey})`);
    },
    COMPILE_TIMEOUT_MS,
  );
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
