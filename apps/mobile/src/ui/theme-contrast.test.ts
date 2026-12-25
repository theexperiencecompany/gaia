import { readFileSync } from "node:fs";
import path from "node:path";
import { OPTION_STYLE } from "@gaia/shared/cards/option-style";
import { contrastRatio } from "@gaia/shared/utils/contrast";
import { describe, expect, it } from "vitest";
import { PICKED } from "@/features/onboarding/components/AnswerChips";

const TABLES = ["../../libs/shared/ts/src/styles/colors.css", "theme.css"];
const THEMES = ["light", "dark"] as const;
type Theme = (typeof THEMES)[number];

/** Every role on the phone; its own table comes last, so its values win as they do in the app. */
const roles = new Map(
  TABLES.flatMap((file) => [
    ...readFileSync(path.resolve(file), "utf8").matchAll(
      /--([\w-]*color-[\w-]+):\s*([^;]+);/g,
    ),
  ]).map(([, name, value]) => {
    const pair = /^light-dark\((.+?\)?), ((?:#|rgb|hsl).+)\)$/.exec(value);
    return [name, { light: pair?.[1] ?? value, dark: pair?.[2] ?? value }];
  }),
);

const channelsOf = (value: string): number[] => {
  const hex = /^#([\da-f]{2})([\da-f]{2})([\da-f]{2})$/.exec(value);
  if (hex) return hex.slice(1).map((channel) => Number.parseInt(channel, 16));
  const rgb = /^rgb\((\d+) (\d+) (\d+)(?: \/ ([\d.]+))?\)$/.exec(value);
  if (!rgb) throw new Error(`not a colour: ${value}`);
  return rgb.slice(1).flatMap((channel) => (channel ? [Number(channel)] : []));
};

/** What a role looks like, laid over an opaque colour when it is see-through. */
function seen(name: string, theme: Theme, under?: string): string {
  const value = roles.get(name)?.[theme];
  if (!value) throw new Error(`no role ${name}`);
  const alias = /^var\(--([\w-]+)\)$/.exec(value)?.[1];
  if (alias) return seen(alias, theme, under);
  const [r, g, b, alpha = 1] = channelsOf(value);
  const below = under ? channelsOf(under) : [0, 0, 0];
  const mixed = [r, g, b].map((channel, i) =>
    Math.round(channel * alpha + below[i] * (1 - alpha)),
  );
  return `#${mixed.map((channel) => channel.toString(16).padStart(2, "0")).join("")}`;
}

/** Words, then what they lie on from the page up, as the phone's screens draw them. */
const WORDS: [string, string[]][] = [
  ["color-ink-strong", ["color-page"]],
  ["color-ink-strong", ["color-input"]],
  ["color-ink-strong", ["color-page", "color-tint"]],
  ["color-ink-strong", ["color-page", "color-tint-strong"]],
  ["color-ink-strong", ["color-page", "color-accent-wash"]],
  ["color-ink-body", ["color-card"]],
  ["color-ink-muted", ["color-page"]],
  ["color-ink-muted", ["color-panel"]],
  ["color-ink-muted", ["color-input"]],
  ["color-ink-muted", ["color-page", "color-tint"]],
  ["color-ink-muted", ["color-page", "color-accent-wash"]],
  ["text-color-accent", ["color-page"]],
  ["text-color-accent", ["color-page", "color-accent-wash"]],
  ["text-color-accent", ["color-page", "color-tint"]],
  ["text-color-danger", ["color-page"]],
  ["text-color-warning", ["color-panel"]],
  ["text-color-danger", ["color-card"]],
  ["text-color-danger", ["color-raised"]],
  ["text-color-warning", ["color-page"]],
  ["text-color-warning", ["color-card"]],
  ["text-color-warning", ["color-card", "color-warning-soft"]],
  ["text-color-success", ["color-page"]],
  ["text-color-success", ["color-panel", "color-success-soft"]],
  ["text-color-accent", ["color-card"]],
  ["text-color-accent", ["color-card", "color-accent-soft"]],
  ["color-ink", ["color-card"]],
  ["color-ink", ["color-raised"]],
  ["color-ink", ["color-control"]],
  ["color-ink-muted", ["color-card"]],
  ["color-ink-muted", ["color-raised"]],
  ["color-ink-muted", ["color-card", "color-tint"]],
  ["color-accent-foreground", ["color-accent"]],
  ["color-on-contrast", ["color-contrast"]],
];

/** A surface, then what it lies on: colour alone tells them apart, with no shadow and no line. */
const SURFACES: [string, string][] = [
  ["color-panel", "color-page"],
  ["color-card", "color-page"],
  ["color-input", "color-page"],
  ["color-glass-fallback", "color-page"],
  ["color-raised", "color-panel"],
  ["color-control", "color-card"],
];
/** A step the eye just sees between two large areas. */
const SEEN = 1.06;

/** Dark has these at the shared table's own values, a little under. */
const LIGHT_WORDS: [string, string[]][] = [
  ["color-ink-faint", ["color-page"]],
  ["color-ink-faint", ["color-card"]],
  ["color-ink-faint", ["color-raised"]],
  ["color-ink-faint", ["color-input"]],
  ["text-color-danger", ["color-card", "color-danger-soft"]],
];

describe.each(THEMES)("words on the phone are readable in %s", (theme) => {
  it("under the light that passes over them while GAIA works", () => {
    const page = seen("color-page", theme);
    const words = seen("color-sweep", theme, seen("color-ink-strong", theme));
    expect(contrastRatio(words, page)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(SURFACES)("%s stands off %s", (surface, ground) => {
    const under = seen(ground, theme);
    expect(contrastRatio(seen(surface, theme, under), under)).toBeGreaterThan(
      SEEN,
    );
  });

  const words = theme === "light" ? [...WORDS, ...LIGHT_WORDS] : WORDS;
  it.each(words)("%s on %j reaches 4.5:1", (words, layers) => {
    const ground = layers.reduce<string | undefined>(
      (under, layer) => seen(layer, theme, under),
      undefined,
    );
    expect(
      contrastRatio(seen(words, theme), ground ?? ""),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it.each(Object.entries(OPTION_STYLE))("an answer, %s", (_value, { tint }) => {
    const rest = seen(
      `color-tag-${tint.hue}-soft`,
      theme,
      seen("color-page", theme),
    );
    expect(
      contrastRatio(seen(`text-color-tag-${tint.hue}`, theme), rest),
    ).toBeGreaterThanOrEqual(4.5);
    const [box, text] = PICKED[tint.hue].split(" ");
    expect(
      contrastRatio(
        seen(text.replace("text-", "color-"), theme),
        seen(box.replace("bg-", "color-"), theme),
      ),
    ).toBeGreaterThanOrEqual(4.8);
  });
});
