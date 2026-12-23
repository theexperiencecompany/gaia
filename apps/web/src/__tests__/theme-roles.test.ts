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
const hex = (name: string, theme: "light" | "dark") => {
  const value = roles.get(name)?.[theme];
  if (!value || !HEX.test(value))
    throw new Error(`${name} has no ${theme} hex`);
  return value;
};

const SURFACES = [
  "page",
  "sidebar",
  "panel",
  "card",
  "menu",
  "inset",
  "raised",
];
const TINTED = ["accent", "success", "warning", "danger"].concat(
  [...roles.keys()].flatMap((name) =>
    name.startsWith("text-color-tag-")
      ? [name.slice("text-color-".length)]
      : [],
  ),
);

const LADDER = [
  "page",
  "panel",
  "card",
  "card-hover",
  "control",
  "control-hover",
];
/** WCAG ratio between neighbours; the smallest step dark has is page to panel. */
const VISIBLE_STEP = 1.05;

describe("each surface stands off the one below it", () => {
  it.each(
    (["light", "dark"] as const).flatMap((theme) =>
      LADDER.slice(1).map((step, i) => [step, LADDER[i], theme] as const),
    ),
  )("%s is further from the page than %s in %s", (step, below, theme) => {
    const page = hex("color-page", theme);
    const from = (name: string) =>
      contrastRatio(hex(`color-${name}`, theme), page);
    expect(from(step) / from(below)).toBeGreaterThanOrEqual(VISIBLE_STEP);
  });
});

it.each(["page", "panel", "card"])(
  "a menu stands off the %s it opens over",
  (under) => {
    expect(
      contrastRatio(hex("color-menu", "light"), hex(`color-${under}`, "light")),
    ).toBeGreaterThanOrEqual(VISIBLE_STEP);
  },
);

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
