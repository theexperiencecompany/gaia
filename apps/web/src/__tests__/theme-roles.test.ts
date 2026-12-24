import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { contrastRatio } from "@/lib/theme/contrast";

const css = readFileSync(
  path.resolve(__dirname, "../../../../libs/shared/ts/src/styles/colors.css"),
  "utf8",
);
const HEX = /^#[0-9a-f]{6}$/;

const roles = new Map(
  [...css.matchAll(/--((?:text-)?color-[\w-]+):\s*([^;]+);/g)].map(
    ([, name, value]) => {
      const pair = value.match(/^light-dark\((.+?), (#.+|rgb\(.+\))\)$/);
      return [
        name,
        pair
          ? { light: pair[1], dark: pair[2] }
          : { light: value, dark: value },
      ];
    },
  ),
);
const hex = (name: string, theme: "light" | "dark"): string => {
  const value = roles.get(name)?.[theme];
  const alias = value?.match(/^var\(--([\w-]+)\)$/)?.[1];
  if (alias) return hex(alias, theme);
  if (!value || !HEX.test(value))
    throw new Error(`${name} has no ${theme} hex`);
  return value;
};

const SURFACES = ["page", "sidebar", "panel", "card", "inset", "raised"];
const TINTED = ["accent", "success", "warning", "danger"].concat(
  [...roles.keys()].flatMap((name) =>
    name.startsWith("text-color-tag-")
      ? [name.slice("text-color-".length)]
      : [],
  ),
);

/** Dark lifts a card off a panel; light has one sheet for both. */
const LADDER = {
  dark: ["page", "panel", "card", "card-hover", "control", "control-hover"],
  light: ["page", "panel", "card-hover", "control", "control-hover"],
};
/** WCAG ratio between neighbours; the smallest step dark has is page to panel. */
const VISIBLE_STEP = 1.05;

describe("each surface stands off the one below it", () => {
  it.each(
    (["light", "dark"] as const).flatMap((theme) =>
      LADDER[theme]
        .slice(1)
        .map((step, i) => [step, LADDER[theme][i], theme] as const),
    ),
  )("%s is further from the page than %s in %s", (step, below, theme) => {
    const page = hex("color-page", theme);
    const from = (name: string) =>
      contrastRatio(hex(`color-${name}`, theme), page);
    expect(from(step) / from(below)).toBeGreaterThanOrEqual(VISIBLE_STEP);
  });
});

/**
 * Two names that look alike in dark are one colour nobody could tell apart there. If light
 * draws them differently, it shows a difference that was never designed.
 */
const LOOKS_ALIKE = 1.03;
const FILLS = [
  "sidebar",
  "panel",
  "card",
  "card-hover",
  "inset",
  "raised",
  "input",
  "control",
  "control-hover",
];
const APART_ON_PURPOSE = new Set([
  // White on the sheet in light: the only way to show a box inside a card without a shadow.
  "panel inset",
  "sidebar inset",
  "card raised",
  // A field and the message box have no edge but their fill, so light gives them the next step.
  "card input",
  "raised input",
]);
const pairs = (names: string[]) =>
  names.flatMap((a, i) => names.slice(i + 1).map((b) => [a, b] as const));

describe("light does not split what dark shows as one colour", () => {
  const alike =
    (prefix: string) => (a: string, b: string, theme: "light" | "dark") =>
      contrastRatio(hex(prefix + a, theme), hex(prefix + b, theme)) <
      LOOKS_ALIKE;

  it.each(pairs(FILLS))("%s and %s", (a, b) => {
    const isAlike = alike("color-");
    const isSplit = isAlike(a, b, "dark") && !isAlike(a, b, "light");
    expect(isSplit).toBe(APART_ON_PURPOSE.has(`${a} ${b}`));
  });

  it.each(
    pairs([
      "ink-strong",
      "ink",
      "ink-body",
      "ink-muted",
      "ink-faint",
      "line",
      "line-strong",
    ]),
  )("%s and %s", (a, b) => {
    const isAlike = alike("color-");
    expect(isAlike(a, b, "dark") && !isAlike(a, b, "light")).toBe(false);
  });
});

it("a card half over a photo still stands off light's page", () => {
  expect(
    contrastRatio(hex("color-pane", "light"), hex("color-page", "light")),
  ).toBeGreaterThanOrEqual(VISIBLE_STEP);
});

describe("light colours are readable", () => {
  it.each(
    SURFACES.flatMap((surface) =>
      ["strong", "", "body", "muted", "faint"].map((step) => [
        step ? `ink-${step}` : "ink",
        surface,
      ]),
    ),
  )("%s on %s reaches 4.5:1", (ink, surface) => {
    expect(
      contrastRatio(
        hex(`color-${ink}`, "light"),
        hex(`color-${surface}`, "light"),
      ),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it.each(TINTED)("%s words on their own tint reach 4.5:1", (name) => {
    expect(
      contrastRatio(
        hex(`text-color-${name}`, "light"),
        hex(`color-${name}-soft`, "light"),
      ),
    ).toBeGreaterThanOrEqual(4.5);
  });
});
