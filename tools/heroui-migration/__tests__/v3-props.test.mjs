import assert from "node:assert/strict";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import jscodeshift from "jscodeshift";

const here = dirname(fileURLToPath(import.meta.url));
const fixture = join(here, "..", "__fixtures__", "flat-button-group.tsx");
const logFile = join(
  mkdtempSync(join(tmpdir(), "heroui-migration-")),
  "manual-review.log",
);
process.env.HEROUI_MIGRATION_LOG = logFile;

const { default: transform } = await import("../codemods/v3-props.cjs");

function run(source) {
  const j = jscodeshift.withParser("tsx");
  return transform(
    { path: fixture, source },
    { jscodeshift: j, j, stats: () => {} },
  );
}

function attr(el, name) {
  const attr = el.openingElement.attributes.find(
    (a) => a.type === "JSXAttribute" && a.name.name === name,
  );
  if (!attr) return null;
  if (!attr.value) return true;
  return attr.value.value ?? null;
}

function textOf(el) {
  return (el.children ?? [])
    .filter((child) => child.type === "JSXText")
    .map((child) => child.value.trim())
    .filter(Boolean)
    .join(" ");
}

test("a flat ButtonGroup applies its fill to every action button", () => {
  const output = run(readFileSync(fixture, "utf8"));
  assert.ok(output, "the fixture should change");

  const j = jscodeshift.withParser("tsx");
  const root = j(output);

  // v3 ButtonGroup has no flat variant, colour, or radius.
  const groups = root.findJSXElements("ButtonGroup").nodes();
  assert.ok(groups.length >= 3);
  for (const group of groups) {
    assert.equal(attr(group, "variant"), null);
    assert.equal(attr(group, "color"), null);
    assert.equal(attr(group, "radius"), null);
  }

  const buttons = root.findJSXElements("Button").nodes().map((node) => ({
    text: textOf(node),
    variant: attr(node, "variant"),
    color: attr(node, "color"),
    iconOnly: attr(node, "isIconOnly") === true,
  }));
  const byText = new Map(
    buttons.filter((button) => button.text).map((button) => [button.text, button]),
  );

  // Group colour reaches the direct child and the Dropdown trigger.
  assert.equal(byText.get("Connect")?.variant, "accent-soft");
  assert.ok(buttons.some((button) => button.iconOnly && button.variant === "accent-soft"));

  // Child colours override the group and become the matching soft fill.
  assert.equal(byText.get("Disconnect")?.variant, "danger-soft");
  assert.equal(byText.get("Share")?.variant, "default-soft");
  assert.equal(byText.get("Default flat")?.variant, "default-soft");

  // A nested flat group owns its own button; the outer group does not repaint it.
  assert.equal(byText.get("Nested danger")?.variant, "danger-soft");
  assert.equal(byText.get("Outer primary")?.variant, "accent-soft");

  // A child's explicit variant wins over the group.
  assert.equal(byText.get("Cancel")?.variant, "ghost");

  // Spread props are opaque; the button is logged and left alone.
  assert.equal(byText.get("Spread ghost")?.variant, null);

  // No group and no colour: v2's default colour applies.
  assert.equal(byText.get("Bare flat")?.variant, "default-soft");
  assert.equal(byText.get("Bare faded")?.variant, "secondary");
  assert.equal(byText.get("Bare primary flat")?.variant, "accent-soft");
  assert.equal(byText.get("Bare default")?.variant, "default-solid");
  assert.equal(byText.get("Bare solid")?.variant, "default-solid");

  // Solid warning has no GAIA solid, so the soft fill keeps the hue.
  assert.equal(byText.get("Bare warning")?.variant, "warning-soft");

  // An unmapped group pair is logged, not remapped to a different hue.
  assert.equal(byText.get("Danger light")?.variant, "light");

  // v2 colour props are consumed; only the menu button stays untouched.
  assert.ok(buttons.every((button) => button.color === null));
  assert.equal(byText.get("Menu action")?.variant, null);

  const log = readFileSync(logFile, "utf8");
  assert.match(log, /ButtonGroup: radius= needs manual rewrite/);
  assert.match(log, /spread props hide the variant and color/);
  assert.match(
    log,
    /UNMAPPED flat ButtonGroup color="danger" variant="light"/,
  );
});
