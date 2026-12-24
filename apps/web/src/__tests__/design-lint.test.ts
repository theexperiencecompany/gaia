// @vitest-environment node
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

/**
 * Plants every known way around the design system and runs the real linters with the real
 * config. A new way to hide a colour goes in BROKEN first, red, then gets its rule.
 */
const REPO = path.resolve(import.meta.dirname, "../../../..");
const PLANTED = "apps/web/src/features/planted";

const BROKEN: Record<string, string> = {
  "a hand-built button": '<button type="button" />',
  "a palette shade": '<div className="bg-zinc-800" />',
  "plain white text": '<div className="text-white" />',
  "a faded white fill": '<div className="hover:bg-white/[0.02]" />',
  "a faded black fill": '<div className="bg-black/40" />',
  "a hex class": '<div className="bg-[#123456]" />',
  "an rgb class": '<div className="text-[rgb(1,2,3)]" />',
  "a shade through var()": '<div className="bg-[var(--color-zinc-800)]" />',
  "a shade through (--var)": '<div className="bg-(--color-zinc-800)" />',
  "a child selector": '<div className="[&>tr]:bg-zinc-800" />',
  "a raw CSS property": '<div className="[background:#123]" />',
  "a gradient stop": '<div className="bg-linear-to-b from-black" />',
  "a shadow with a colour": '<div className="shadow-[0_0_4px_#000]" />',
  "a ring": '<div className="ring-zinc-700" />',
  "a divider": '<div className="divide-y divide-zinc-700" />',
  "a placeholder": '<input className="placeholder:text-zinc-500" />',
  "an svg fill class": '<svg className="fill-zinc-500" />',
  "an svg fill": '<svg fill="#ffffff" />',
  "an svg stroke by name": '<svg stroke="white" />',
  "an icon colour prop": '<Icon color="#ffffff" />',
  "a style value": '<div style={{ color: "#ffffff" }} />',
  "a named style value": '<div style={{ background: "black" }} />',
  "a style border": '<div style={{ border: "1px solid #fff" }} />',
  "a style gradient":
    '<div style={{ background: "linear-gradient(#fff, #000)" }} />',
  "a style built in a template": `<div style={{ background: \`linear-gradient(#ffffff \${n}%, red)\` }} />`,
  "a CSS variable value": '<div style={{ "--x": "#ffffff" }} />',
  "a style held in a constant": "<div style={STYLE} />",
  "a spread style": "<div style={{ ...STYLE }} />",
  "a motion style": '<m.div style={{ backgroundColor: "#111111" }} />',
  "a motion target": '<m.div animate={{ backgroundColor: "#111111" }} />',
  "a motion class": '<m.div className="bg-zinc-800" />',
  "a class held in a constant": "<div className={CLASS} />",
  "a class held in an object": "<div className={CLASSES.a} />",
  "a class in cn()": '<div className={cn("p-1", a && "bg-zinc-800")} />',
  "a class in a ternary": '<div className={a ? "bg-zinc-800" : ""} />',
  "a class in a template": `<div className={\`p-1 \${a ? "bg-zinc-800" : ""}\`} />`,
  "a class built from a variable": `<div className={\`bg-\${n}-500\`} />`,
  "a class in a variant function": "<div className={VARIANTS()} />",
  "a class in another prop": '<Foo bodyClassName="bg-zinc-800" />',
  "a class added in script":
    '<div ref={(e) => e?.classList.add("bg-zinc-800")} />',
  "a style set in script":
    '<div ref={(e) => { if (e) e.style.color = "#ffffff"; }} />',
  "a canvas fill":
    '<canvas ref={(e) => { const c = e?.getContext("2d"); if (c) c.fillStyle = "#ffffff"; }} />',
  "a style tag": '<style>{".a{color:#ffffff}"}</style>',
  "a restyled dialog": '<Modal.Dialog className="bg-control" />',
  "a restyled tab list": '<Tabs.List className="rounded-xl" />',
  "a restyled key": '<Kbd className="bg-control">a</Kbd>',
  "a restyled button": '<GaiaButton className="bg-control">a</GaiaButton>',
  "a class nested in a variant":
    '<Chip className={toneVariants({ className: "bg-zinc-800" })}>a</Chip>',
  "a one-off type size": '<div className="text-[13px]" />',
  "a thin weight": '<p className="font-light" />',
  "a heavy small label": '<p className="text-xs font-semibold" />',
  "a half-weight title": '<h2 className="text-xl font-medium" />',
  "a one-off letter spacing": '<h2 className="tracking-tight" />',
  "a one-off line height": '<p className="text-sm leading-snug" />',
  "a one-off padding": '<div className="p-[13px]" />',
  "a one-off radius": '<div className="rounded-[13px]" />',
  "a one-off layer": '<div className="z-[999]" />',
  "a numbered top layer": '<div className="z-50" />',
  "an unknown class": '<div className="bg-crad" />',
  "a misspelt role": '<div className="text-ink-strng" />',
  "a see-through surface": '<div className="bg-card/50" />',
  "faded ink": '<div className="text-ink/40" />',
  "ink as a fill": '<div className="bg-ink" />',
  "a part pinned to dark": '<div className="dark p-2" />',
  "a colour only dark has": '<div className="dark:bg-card" />',
  "a colour only light has": '<div className="light:hover:bg-card" />',
  "a forced shade": '<div className="bg-zinc-800!" />',
  "a shadow": '<div className="shadow-lg" />',
  "a drop shadow": '<div className="hover:drop-shadow-md" />',
  "a style shadow": '<div style={{ boxShadow: "0 0 4px" }} />',
  "a hand-made card": '<div className="rounded-2xl bg-card p-4" />',
};

const FINE: Record<string, string> = {
  "a role": '<div className="flex bg-card text-ink-muted" />',
  "a fixed colour over a photo":
    '<div className="on-media bg-scrim/40 text-on-dark" />',
  "a text style":
    '<p className="text-sm font-medium leading-relaxed sm:text-base" />',
  "a printed heading": '<h1 className="font-serif text-5xl font-light" />',
  "a role in a style": '<div style={{ "--picked": "var(--color-accent)" }} />',
  "a layer for this theme's layout": '<div className="z-10 light:hidden" />',
  "an issue number and a channel": '<p title="Never post to #general">#214</p>',
};

const HEADER = `import { Chip, Kbd, Modal, Tabs } from "@heroui/react";
import * as m from "motion/react-m";
import { tv } from "tailwind-variants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";
import { toneVariants } from "@shared/cards/tone";
`;
const HELD: [string, string][] = [
  ["{CLASS}", 'const CLASS = "bg-zinc-800";'],
  ["{CLASSES.a}", 'const CLASSES = { a: "bg-zinc-800" };'],
  ["STYLE", 'const STYLE = { color: "#ffffff" };'],
  ["{VARIANTS()}", 'const VARIANTS = tv({ base: "bg-zinc-800" });'],
];

const slug = (name: string) => name.replace(/\W+/g, "-");
let sandbox: string;
let reported: string;

function linkAllBut(relative: string, skipped: string): void {
  fs.mkdirSync(path.join(sandbox, relative), { recursive: true });
  for (const entry of fs.readdirSync(path.join(REPO, relative))) {
    if (entry === skipped || entry === ".git") continue;
    fs.symlinkSync(
      path.join(REPO, relative, entry),
      path.join(sandbox, relative, entry),
    );
  }
}

/** A linter exits non-zero when it finds something, so only a failure to start is an error. */
function lint(command: string, args: string[]): string {
  const run = spawnSync(command, args, {
    cwd: sandbox,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  if (run.error) throw run.error;
  return run.stdout + run.stderr;
}

beforeAll(() => {
  sandbox = fs.mkdtempSync(path.join(os.tmpdir(), "design-lint-"));
  linkAllBut("", "apps");
  linkAllBut("apps", "web");
  linkAllBut("apps/web", "src");
  linkAllBut("apps/web/src", "features");
  const planted = path.join(sandbox, PLANTED);
  fs.mkdirSync(planted, { recursive: true });
  for (const [name, jsx] of Object.entries({ ...BROKEN, ...FINE })) {
    const held = HELD.filter(([use]) => jsx.includes(use)).map(([, d]) => d);
    fs.writeFileSync(
      path.join(planted, `${slug(name)}.tsx`),
      `${HEADER}${held.join("\n")}\nexport const Demo = ({ a, n, Icon, Foo }) => ${jsx};\n`,
    );
  }
  execFileSync("git", ["init", "-q"], { cwd: sandbox });
  execFileSync("git", ["add", PLANTED], { cwd: sandbox });
  const bin = path.join(REPO, "node_modules/.bin");
  const biome = lint(path.join(bin, "biome"), [
    "lint",
    "--max-diagnostics=none",
    PLANTED,
  ]);
  reported = [
    lint(path.join(bin, "oxlint"), [PLANTED, "--format=unix"]),
    // Of Biome's own rules only the banned elements are about design; accessibility and unused code are not.
    biome
      .split("\n")
      .filter((line) => / plugin |noRestrictedElements/.test(line))
      .join("\n"),
    lint("node", ["scripts/ci/checks.mjs", "heroui-style-overrides"]),
  ].join("\n");
}, 90_000);

afterAll(() => fs.rmSync(sandbox, { recursive: true, force: true }));

describe("the design linters", () => {
  it.each(Object.keys(BROKEN))("catch %s", (name) => {
    expect(reported).toContain(`planted/${slug(name)}.tsx`);
  });

  it.each(Object.keys(FINE))("allow %s", (name) => {
    expect(reported).not.toContain(`planted/${slug(name)}.tsx`);
  });
});
