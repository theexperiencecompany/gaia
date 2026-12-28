// The HeroUI usage rules behind `checks.mjs heroui-style-overrides` and
// `checks.mjs heroui-usage`; never run directly. Both read one parse of each
// file and one binding table, so an aliased import, a namespace import or a
// class list held in a constant is seen the same way by every rule.
//
// heroui-style-overrides: a component imported from "@heroui/react" (or a GAIA
// wrapper around one) takes its colour, background, border colour, radius and
// padding from the token bridge and gaia layer in apps/web/src/app/styles, or
// from a variant function in components/shared — never from a className or
// style prop at the call site, whether written inline or held in a constant.
// Layout utilities stay free.
//
// heroui-usage: no v2 HeroUI API, every control rendered with its parts, and
// the GAIA wrapper wherever one replaces a bare HeroUI component. It also keeps
// every button the same: none written by hand, no icon in another colour than
// the words beside it, and one main button in a row. A sidebar row keeps the
// row look, and a place with nothing in it renders EmptyState.
//
// A Biome GritQL plugin cannot express these: GritQL cannot regex the content
// of a string literal, nor follow cn()/clsx() arguments, constants or an
// aliased import binding.
import { existsSync, readFileSync } from "node:fs";
import { posix } from "node:path";
import { parse } from "@babel/parser";
import traverse from "@babel/traverse";


export const HEROUI_SCANNED_ROOTS = [
  "apps/web/src/",
  "libs/shared/ts/src/",
  "apps/desktop/src/",
];

export const HEROUI_WRAPPER_DIR = "apps/web/src/components/shared/";

// The wrappers whose whole job is HeroUI's look; their own className is the design system.
export const HEROUI_SANCTIONED_FILES = new Set([
  `${HEROUI_WRAPPER_DIR}GaiaButton.tsx`,
  `${HEROUI_WRAPPER_DIR}LinkButton.tsx`,
]);

// A bare HeroUI component -> the GAIA wrapper that replaces it everywhere but its own file.
const REQUIRED_WRAPPERS = new Map([
  ["Button", "GaiaButton"],
  ["Select.Value", "GaiaSelectValue"],
  ["ListBox.Item", "GaiaListBoxItem"],
]);

// A collapsing part keeps its own padding and margin when closed, so its spacing goes on the content inside.
const COLLAPSING_PARTS = new Set(["Accordion.Panel", "Disclosure.Panel"]);
const BOX_SPACING = /^-?(p|m)[xytrblse]?-|^space-[xy]-/;

// v2 laid a window's body out as a column; v3's is a plain block, where a gap does nothing.
const BLOCK_PARTS = new Set(["Modal.Body"]);
const LAYS_OUT_CHILDREN = /^(inline-)?(flex|grid)$/;

// v3 renders only the parts a Switch or Checkbox is given: self-closing, it renders an empty div.
const PART_CONTROLS = new Set(["Switch", "Checkbox"]);

// v3's Tooltip opens only for a child that takes React Aria's trigger props (FocusableContext): a HeroUI
// button or link, a GAIA wrapper around one, Focusable, or Tooltip.Trigger around anything else. A plain
// element, a Next.js link or a shadcn button never receives them, so the tooltip never opens.
const TOOLTIP_PARTS = new Set(["Tooltip.Content", "Tooltip.Trigger", "Tooltip.Arrow"]);
const HERO_TOOLTIP_TRIGGERS = new Set(["Button", "Link", "ToggleButton", "CloseButton"]);
const WRAPPER_TOOLTIP_TRIGGERS = new Set(["GaiaButton", "LinkButton"]);
const RAC = "react-aria-components";

const V2_ONLY_EXPORTS = new Set(["useDisclosure", "HeroUIProvider"]);
const V2_BUTTON_PROPS = new Set([
  "isLoading",
  "onClick",
  "startContent",
  "endContent",
  "radius",
  "color",
]);
const V2_ANY_PROPS = new Set(["classNames", "labelPlacement"]);
const V2_VARIANTS = new Set([
  "flat",
  "light",
  "bordered",
  "faded",
  "solid",
  "shadow",
  "underlined",
  "splitted",
]);

// The components that draw a button, by the module that exports them; @card-kit re-exports the first two.
const BUTTON_COMPONENTS = new Set(["Button", "GaiaButton", "LinkButton"]);
const BUTTON_MODULE = /(?:components\/shared\/(?:GaiaButton|LinkButton)|components\/ui\/button|^@card-kit)$/;
const PLAIN_BUTTON_MODULE = /components\/ui\/button$/;
const PLAIN_BUTTON_DIR = "apps/web/src/components/ui/";
// Elements people dress up as a button.
const PRESSABLE_ELEMENTS = new Set(["button", "a", "Link", "NextLink", "SiteLink", "LocaleLink", "m.button", "m.a"]);
// A filled or outlined pill with its label on one line; a card, a row and a tile stack or stretch.
const BUTTON_FILL = /^(?:bg-(?:accent|contrast|void|control|default|sheet|danger|success|warning|picked)|border(?:$|-(?!0|none|transparent)))/;
const BUTTON_ROW = /^(?:inline-flex|items-center)$/;
const NOT_A_BUTTON = /^(?:w-full|flex-1|flex-col|text-left|text-start|items-start|sr-only|absolute)$/;
// The sidebar's rows are a menu: only there, and always there, a full-width row takes a nav variant.
const SIDEBAR_DIR = "apps/web/src/components/layout/sidebar/";
// Drawn by its own feature, shown as a row of the sidebar.
const SIDEBAR_ROWS_ELSEWHERE = new Set(["apps/web/src/features/todo/components/TodoModal.tsx"]);
const NAV_VARIANT = /^nav(?:-|$)/;
// "No pins yet", "Nothing saved yet", "No results found": what EmptyState is for.
const NOTHING_HERE = /^(?:No [\w ]+ (?:yet|found|available)\b|No results\b|Nothing [\w ]*(?:yet|here|found)\b)/;
const EMPTY_STATE_FILE = `${HEROUI_WRAPPER_DIR}EmptyState.tsx`;

const ICON_NAME = /(?:Icon|^Chevron\w*|^svg)$/;
const ICON_COLOR_PROPS = new Set(["color", "fill", "stroke"]);
const UNCOLORED = /^(?:none|currentcolor)$/i;

const VARIANT_MODULE = /\/(\w+Variants|shape)$/;

// Skeleton has no shape of its own: its radius is the placeholder's layout.
const UNSTYLED_COMPONENTS = new Set(["Skeleton"]);

const HEROUI = "@heroui/react";
const HEROUI_PACKAGES = /^@heroui\/([\w-]+)/;
const V3_PACKAGES = new Set(["react", "styles"]);

const TEXT_NON_COLOR =
  /^text-([23]?xs|sm|base|lg|[2-9]?xl|left|center|right|justify|start|end|wrap|nowrap|balance|pretty|ellipsis|clip|\[\d[^\]]*\]|\[length:[^\]]*\])$/;
const BORDER_NON_COLOR =
  /^border(-[xytrblse])?(-(\d+|\[\d[^\]]*\]|\[length:[^\]]*\]|solid|dashed|dotted|double|none|hidden|collapse|separate|spacing.*))?$/;
const PADDING = /^p[xytrblse]?-/;
const ROUNDED = /^rounded($|-)/;

const STYLE_KEY =
  /^(color|background.*|border|border(Top|Right|Bottom|Left|Inline|Block)(Start|End)?|border.*Color|border.*Radius|padding.*)$/;

// Every traversal below is noScope: no rule asks babel for a scope, and building them was half the scan.

const MODULE_EXTENSIONS = [".ts", ".tsx", "/index.ts", "/index.tsx"];

/** The utility a class token names once its variants (hover:, md:, data-[x]:) and !/- are stripped. */
function utilityOf(token) {
  let depth = 0;
  let cut = 0;
  for (let i = 0; i < token.length; i++) {
    const c = token[i];
    if (c === "[" || c === "(") depth++;
    else if (c === "]" || c === ")") depth--;
    else if (c === ":" && depth === 0) cut = i + 1;
  }
  return token.slice(cut).replace(/^!/, "").replace(/!$/, "").replace(/^-/, "");
}

function isStylingToken(token) {
  const utility = utilityOf(token);
  if (utility.startsWith("bg-")) return true;
  if (ROUNDED.test(utility) || PADDING.test(utility)) return true;
  if (utility.startsWith("text-")) return !TEXT_NON_COLOR.test(utility);
  if (utility.startsWith("border-")) return !BORDER_NON_COLOR.test(utility);
  return false;
}

/** The repo path (no extension) an import names, for the alias and relative forms. */
function importTarget(file, source) {
  if (source.startsWith("@/") && file.startsWith("apps/web/src/")) {
    return `apps/web/src/${source.slice(2)}`;
  }
  if (source.startsWith(".")) return posix.join(posix.dirname(file), source);
  return null;
}

function moduleFile(target) {
  if (existsSync(target) && /\.tsx?$/.test(target)) return target;
  return MODULE_EXTENSIONS.map((ext) => target + ext).find((f) => existsSync(f)) ?? null;
}

function parseTsx(file, src) {
  return parse(src, {
    sourceType: "module",
    plugins: ["typescript", "jsx", "decorators"],
    errorRecovery: true,
    sourceFilename: file,
  });
}

/** One parsed module: its AST, const initialisers and import bindings, shared by every rule. */
class Module {
  static #cache = new Map();

  static load(file, src) {
    if (src === undefined && Module.#cache.has(file)) return Module.#cache.get(file);
    const module = new Module(file, src ?? readFileSync(file, "utf8"));
    if (src === undefined) Module.#cache.set(file, module);
    return module;
  }

  constructor(file, src) {
    this.file = file;
    this.ast = parseTsx(file, src);
    this.consts = new Map();
    this.imports = new Map();
    this.heroNamed = new Map();
    this.heroNamespaces = new Set();
    for (const stmt of this.ast.program.body) {
      if (stmt.type !== "ImportDeclaration") continue;
      for (const spec of stmt.specifiers) {
        const local = spec.local.name;
        const imported =
          spec.type === "ImportSpecifier" ? (spec.imported.name ?? spec.imported.value) : null;
        this.imports.set(local, { source: stmt.source.value, imported });
        if (stmt.source.value !== HEROUI) continue;
        if (spec.type === "ImportNamespaceSpecifier") this.heroNamespaces.add(local);
        if (imported && /^[A-Z]/.test(imported)) this.heroNamed.set(local, imported);
      }
    }
    // Set on reaching the declarator, not its declaration: of two with one name the last read stays.
    const constant = new Set();
    traverse.default.cheap(this.ast, (node) => {
      if (node.type === "VariableDeclaration" && node.kind === "const") {
        for (const declarator of node.declarations) constant.add(declarator);
      } else if (constant.has(node) && node.id.type === "Identifier" && node.init) {
        this.consts.set(node.id.name, node.init);
      }
    });
  }

  /** The module an imported binding comes from, and the name it has there; null for packages. */
  importedConst(name) {
    const binding = this.imports.get(name);
    if (!binding?.imported) return null;
    const target = importTarget(this.file, binding.source);
    const file = target && moduleFile(target);
    return file ? { module: Module.load(file), name: binding.imported } : null;
  }

  /** The expression a const name is bound to here or in the module it is imported from. */
  resolve(name, seen) {
    const key = `${this.file}#${name}`;
    if (seen.has(key)) return null;
    seen.add(key);
    if (this.consts.has(name)) return { module: this, node: this.consts.get(name) };
    const imported = this.importedConst(name);
    return imported ? imported.module.resolve(imported.name, seen) : null;
  }
}

/** Every string a className expression can evaluate to, read through constants, cn()/clsx(), ternaries, arrays and render functions. */
function classStrings(module, node, out, seen = new Set()) {
  if (!node) return out;
  const recurse = (child) => classStrings(module, child, out, seen);
  switch (node.type) {
    case "StringLiteral":
      out.push(node.value);
      break;
    case "TemplateLiteral":
      for (const quasi of node.quasis) out.push(quasi.value.cooked ?? "");
      node.expressions.forEach(recurse);
      break;
    case "JSXExpressionContainer":
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "ParenthesizedExpression":
      recurse(node.expression);
      break;
    case "Identifier": {
      const bound = module.resolve(node.name, seen);
      if (bound && bound.node.type !== "ObjectExpression") {
        classStrings(bound.module, bound.node, out, seen);
      }
      break;
    }
    case "MemberExpression": {
      if (node.computed || node.object.type !== "Identifier") break;
      const bound = module.resolve(node.object.name, seen);
      if (bound?.node.type !== "ObjectExpression") break;
      const prop = bound.node.properties.find(
        (p) => p.type === "ObjectProperty" && (p.key.name ?? p.key.value) === node.property.name,
      );
      if (prop) classStrings(bound.module, prop.value, out, seen);
      break;
    }
    case "CallExpression":
      node.arguments.forEach(recurse);
      break;
    case "ConditionalExpression":
      recurse(node.consequent);
      recurse(node.alternate);
      break;
    case "LogicalExpression":
    case "BinaryExpression":
      recurse(node.left);
      recurse(node.right);
      break;
    case "ArrayExpression":
      node.elements.forEach(recurse);
      break;
    case "ObjectExpression":
      for (const prop of node.properties) {
        if (prop.type !== "ObjectProperty") continue;
        const keyType = prop.key.type;
        const key = keyType === "StringLiteral" ? prop.key.value : prop.key.name;
        // A variant call's className option ({ className: "bg-x" }) is a class list; other keys are cn() conditions.
        if (key === "className" && !prop.computed) recurse(prop.value);
        else if (keyType === "StringLiteral") out.push(key);
        else if (keyType === "Identifier" && !prop.computed) out.push(key);
      }
      break;
    case "ArrowFunctionExpression":
      recurse(node.body);
      break;
    default:
      break;
  }
  return out;
}

function styleKeys(node) {
  const expr = node?.type === "JSXExpressionContainer" ? node.expression : node;
  if (expr?.type !== "ObjectExpression") return [];
  const keys = [];
  for (const p of expr.properties) {
    if (p.type !== "ObjectProperty" || p.computed) continue;
    const key = p.key.type === "Identifier" ? p.key.name : p.key.value;
    if (typeof key === "string" && STYLE_KEY.test(key)) keys.push(key);
  }
  return keys;
}

function mentionsIdentifier(node, name) {
  if (!node || typeof node !== "object") return false;
  if (node.type === "Identifier" && node.name === name) return true;
  return Object.entries(node).some(
    ([key, child]) =>
      key !== "loc" &&
      (Array.isArray(child)
        ? child.some((c) => mentionsIdentifier(c, name))
        : child?.type && mentionsIdentifier(child, name)),
  );
}

function exportedComponentName(stmt) {
  if (stmt?.type !== "ExportNamedDeclaration") return null;
  const decl = stmt.declaration;
  const name =
    decl?.type === "FunctionDeclaration"
      ? decl.id?.name
      : decl?.type === "VariableDeclaration"
        ? decl.declarations[0]?.id?.name
        : null;
  return name && /^[A-Z]/.test(name) ? name : null;
}

/** The HeroUI (or wrapper) component a JSX tag names (`Modal.Body` -> "Modal.Body"), or null. */
function heroTag(name, module, wrappers) {
  const parts = [];
  let node = name;
  while (node.type === "JSXMemberExpression") {
    parts.unshift(node.property.name);
    node = node.object;
  }
  if (node.type !== "JSXIdentifier") return null;
  if (module.heroNamed.has(node.name)) {
    return [module.heroNamed.get(node.name), ...parts].join(".");
  }
  if (module.heroNamespaces.has(node.name) && parts.length > 0) return parts.join(".");
  const binding = module.imports.get(node.name);
  const target = binding?.imported && importTarget(module.file, binding.source);
  if (target && wrappers.get(target)?.has(binding.imported)) {
    return [binding.imported, ...parts].join(".");
  }
  return null;
}

// "\x40heroui/react" is the same import: a file with such an escape is always parsed.
const ESCAPED_CHARACTER = /\\[xu]/;

/** Whether src can name a HeroUI component or a GAIA wrapper at all; if not, no override is in it. */
function mayStyleHero(file, src) {
  return (
    src.includes(HEROUI) ||
    src.includes("shared/") ||
    file.startsWith(HEROUI_WRAPPER_DIR) ||
    ESCAPED_CHARACTER.test(src)
  );
}

/** The components a shared file exports that pass their own className to a HeroUI or variant-styled element. */
export function heroWrappersIn(file, src) {
  const module = Module.load(file, src);
  const variantFns = new Set();
  for (const [local, binding] of module.imports) {
    if (VARIANT_MODULE.test(binding.source)) variantFns.add(local);
  }
  const wrappers = new Set();
  traverse.default(module.ast, {
    noScope: true,
    JSXOpeningElement(nodePath) {
      const top = nodePath.findParent((p) => p.parentPath?.isProgram());
      const component = exportedComponentName(top?.node);
      if (!component) return;
      const attrs = nodePath.node.attributes;
      const classAttr = attrs.find((a) => a.type === "JSXAttribute" && a.name.name === "className");
      const classExpr = classAttr?.value?.expression;
      const styled =
        heroTag(nodePath.node.name, module, new Map()) !== null ||
        (classExpr?.type === "CallExpression" && variantFns.has(classExpr.callee.name));
      const forwards =
        mentionsIdentifier(classAttr?.value, "className") ||
        attrs.some((a) => a.type === "JSXSpreadAttribute");
      if (styled && forwards) wrappers.add(component);
    },
  });
  return wrappers;
}

/** Each override as `{ line, entry }`; entry is `<file>:<Component>:<token or style key>`. */
export function heroStyleOverridesIn(file, src, wrappers) {
  if (!mayStyleHero(file, src)) return [];
  const module = Module.load(file, src);
  const found = [];
  traverse.default(module.ast, {
    noScope: true,
    JSXOpeningElement(nodePath) {
      const tag = heroTag(nodePath.node.name, module, wrappers);
      if (!tag || UNSTYLED_COMPONENTS.has(tag.split(".")[0])) return;
      const line = nodePath.node.loc.start.line;
      for (const attr of nodePath.node.attributes) {
        if (attr.type !== "JSXAttribute") continue;
        if (attr.name.name === "className") {
          const tokens = classStrings(module, attr.value, [])
            .flatMap((s) => s.split(/\s+/))
            .filter(Boolean);
          for (const token of new Set(tokens.filter(isStylingToken))) {
            found.push({ line, entry: `${file}:${tag}:${token}` });
          }
        } else if (attr.name.name === "style") {
          for (const key of styleKeys(attr.value)) {
            found.push({ line, entry: `${file}:${tag}:style.${key}` });
          }
        }
      }
    },
  });
  return found;
}

function attrStringValues(module, attr) {
  if (!attr.value) return [];
  if (attr.value.type === "StringLiteral") return [attr.value.value];
  return classStrings(module, attr.value, []);
}

// Buttons whose only content can be an icon; shared icons are aria-hidden, so the name must come from a label.
const ICON_BUTTONS = new Set(["Button", "GaiaButton", "LinkButton"]);
const NAME_ATTRS = new Set(["aria-label", "aria-labelledby"]);

/** An isIconOnly HeroUI or GAIA button with no aria-label, aria-labelledby or spread props that could carry one. */
function isUnlabelledIconButton(node, module) {
  if (node.name.type !== "JSXIdentifier") return false;
  const local = node.name.name;
  const imported = module.heroNamed.get(local) ?? module.imports.get(local)?.imported;
  if (!ICON_BUTTONS.has(imported)) return false;
  const attrs = node.attributes;
  const iconOnly = attrs.some(
    (a) =>
      a.type === "JSXAttribute" &&
      a.name.name === "isIconOnly" &&
      !(a.value?.type === "JSXExpressionContainer" && a.value.expression.type === "BooleanLiteral" && !a.value.expression.value),
  );
  if (!iconOnly) return false;
  return !attrs.some((a) => a.type === "JSXSpreadAttribute" || NAME_ATTRS.has(a.name?.name));
}

/** Each child of a HeroUI Tooltip that can never open it, as `{ line, message }`. */
/** Whether a JSX element renders the named HeroUI part anywhere inside it. */
function rendersPart(elementPath, part, module) {
  let found = false;
  elementPath.traverse({
    noScope: true,
    JSXOpeningElement(inner) {
      if (heroTag(inner.node.name, module, new Map()) === part) {
        found = true;
        inner.stop();
      }
    },
  });
  return found;
}

function invalidTooltipTriggers(element, module) {
  const found = [];
  for (const child of element.children) {
    if (child.type !== "JSXElement") continue;
    const opening = child.openingElement;
    const line = opening.loc.start.line;
    const tag = heroTag(opening.name, module, new Map());
    if (tag === "Tooltip.Trigger") {
      const classAttr = opening.attributes.find((a) => a.type === "JSXAttribute" && a.name.name === "className");
      const classes = classStrings(module, classAttr?.value, []).flatMap((c) => c.split(/\s+/));
      if (classes.some((token) => utilityOf(token) === "contents")) {
        found.push({ line, message: "<Tooltip.Trigger className=\"contents\">: a box-less trigger anchors the tooltip at 0,0; use Focusable around an interactive child" });
      }
      continue;
    }
    if (TOOLTIP_PARTS.has(tag) || HERO_TOOLTIP_TRIGGERS.has(tag)) continue;
    const local = opening.name.type === "JSXIdentifier" ? opening.name.name : null;
    const binding = local ? module.imports.get(local) : null;
    if (binding?.source === RAC && binding.imported === "Focusable") continue;
    if (binding && WRAPPER_TOOLTIP_TRIGGERS.has(binding.imported) && importTarget(module.file, binding.source)?.startsWith(HEROUI_WRAPPER_DIR)) continue;
    const name = tag ?? jsxName(opening.name);
    found.push({ line, message: `<Tooltip> around <${name}>: it never receives React Aria's trigger props, so the tooltip never opens; wrap it in Focusable (interactive) or Tooltip.Trigger` });
  }
  return found;
}

function jsxName(name) {
  return name.type === "JSXMemberExpression" ? `${jsxName(name.object)}.${name.property.name}` : name.name;
}

/** The binding behind a tag that draws a button, or null. */
function buttonBinding(name, module) {
  if (name.type !== "JSXIdentifier") return null;
  const binding = module.imports.get(name.name);
  const isButton = BUTTON_COMPONENTS.has(binding?.imported) && BUTTON_MODULE.test(binding.source);
  return isButton ? binding : null;
}

function attrNamed(opening, name) {
  return opening.attributes.find((a) => a.type === "JSXAttribute" && a.name.name === name);
}

function classTokens(module, opening) {
  return classStrings(module, attrNamed(opening, "className")?.value, [])
    .flatMap((s) => s.split(/\s+/))
    .filter(Boolean)
    .map(utilityOf);
}

/** A native button or a link whose classes draw a button: a fill or outline, round corners and side padding on one line. */
function isHandMadeButton(opening, module) {
  if (!PRESSABLE_ELEMENTS.has(jsxName(opening.name))) return false;
  const tokens = classTokens(module, opening);
  const has = (pattern) => tokens.some((token) => pattern.test(token));
  return has(ROUNDED) && has(BUTTON_FILL) && has(/^px-(?!0|1(?:\.5)?$)/) && has(BUTTON_ROW) && !has(NOT_A_BUTTON);
}

/** The first colour an icon sets for itself; one chosen by a condition is a state (a filled heart), which only an icon-only button may show. */
function ownIconColor(opening, module, isIconOnly) {
  for (const attr of opening.attributes) {
    if (attr.type !== "JSXAttribute") continue;
    const name = attr.name.name;
    const isState = attr.value?.type === "JSXExpressionContainer" && attr.value.expression.type === "ConditionalExpression";
    if (isState && isIconOnly) continue;
    if (name === "className") {
      const token = classStrings(module, attr.value, [])
        .flatMap((s) => s.split(/\s+/))
        .find((t) => /^(?:text|fill|stroke)-/.test(utilityOf(t)) && isIconColor(utilityOf(t)));
      if (token) return token;
    } else if (ICON_COLOR_PROPS.has(name)) {
      const value = attrStringValues(module, attr).find((v) => !UNCOLORED.test(v));
      if (value) return `${name}="${value}"`;
    }
  }
  return null;
}

function isIconColor(utility) {
  if (utility.startsWith("text-")) return !TEXT_NON_COLOR.test(utility) && utility !== "text-current";
  return !/-(?:none|current|\d+)$/.test(utility);
}

/** Every icon inside a button that is not the colour of the button's words, as `{ line, message }`. */
function colouredIcons(elementPath, module) {
  const found = [];
  const isIconOnly = attrNamed(elementPath.node.openingElement, "isIconOnly") !== undefined;
  elementPath.traverse({
    noScope: true,
    JSXOpeningElement(inner) {
      const name = jsxName(inner.node.name);
      if (!ICON_NAME.test(name)) return;
      const color = ownIconColor(inner.node, module, isIconOnly);
      if (!color) return;
      found.push({
        line: inner.node.loc.start.line,
        message: `<${name}> sets ${color} inside a button: an icon is the colour of the words beside it. Set the button's variant or tone instead`,
      });
    },
  });
  return found;
}

/** A second main button beside the first, as `{ line, message }`. */
function rivalMainButtons(element, module) {
  const mains = element.children.filter((child) => {
    if (child.type !== "JSXElement" || !buttonBinding(child.openingElement.name, module)) return false;
    const variant = attrNamed(child.openingElement, "variant");
    return !variant || variant.value?.value === "primary";
  });
  return mains.slice(1).map((child) => ({
    line: child.openingElement.loc.start.line,
    message: 'two main buttons side by side: only one is raised, give the others variant="default-soft"',
  }));
}

/** Each way a button can drift from the one look, as `{ line, message }`. */
function buttonDrift(elementPath, module, file) {
  const opening = elementPath.node.openingElement;
  const line = opening.loc.start.line;
  const found = rivalMainButtons(elementPath.node, module);
  const binding = buttonBinding(opening.name, module);
  const isNav = Boolean(binding) && attrStringValues(module, attrNamed(opening, "variant") ?? {}).some((v) => NAV_VARIANT.test(v));
  // a sidebar row is a menu item: its icon may keep its own colour
  if (binding && !isNav) found.push(...colouredIcons(elementPath, module));
  if (binding && attrNamed(opening, "variant")?.value?.value === "default-soft" && attrNamed(opening, "tone")?.value?.value === "accent") {
    found.push({ line, message: 'a grey button with blue words: drop tone="accent", or make it the main button with variant="primary"' });
  }
  if (binding && PLAIN_BUTTON_MODULE.test(binding.source) && !file.startsWith(PLAIN_BUTTON_DIR)) {
    const parent = elementPath.parentPath?.node;
    if (parent?.type !== "JSXElement" || !attrNamed(parent.openingElement, "asChild")) {
      found.push({ line, message: "<Button> from components/ui/button: it is only the element under a Radix asChild trigger; use GaiaButton" });
    }
  }
  if (binding && binding.imported !== "Button") {
    const isRow = classTokens(module, opening).includes("justify-start");
    if (isNav && !file.startsWith(SIDEBAR_DIR) && !SIDEBAR_ROWS_ELSEWHERE.has(file)) {
      found.push({ line, message: "a nav variant outside the sidebar: it is the look of the sidebar's rows; use default-soft or ghost" });
    } else if (isRow && !isNav && file.startsWith(SIDEBAR_DIR) && !file.includes("right-variants")) {
      found.push({ line, message: 'a sidebar row drawn as a button: use variant="nav", "nav-active" or "nav-accent"' });
    }
  }
  if (isHandMadeButton(opening, module)) {
    found.push({
      line,
      message: `<${jsxName(opening.name)}> dressed as a button: use GaiaButton, LinkButton, or buttonVariants() on a SiteLink`,
    });
  }
  return found;
}

/** Each v2 leftover, missing control part or bare component a GAIA wrapper replaces, as `{ line, message }`. */
export function heroUsageIn(file, src) {
  // Outside JSX the rules read only the @heroui imports.
  if (file.endsWith(".ts") && !src.includes("@heroui/") && !ESCAPED_CHARACTER.test(src)) {
    return [];
  }
  const module = Module.load(file, src);
  const found = [];
  for (const stmt of module.ast.program.body) {
    if (stmt.type !== "ImportDeclaration") continue;
    const pkg = stmt.source.value.match(HEROUI_PACKAGES)?.[1];
    if (!pkg) continue;
    const line = stmt.loc.start.line;
    if (!V3_PACKAGES.has(pkg)) found.push({ line, message: `import from @heroui/${pkg}` });
    for (const spec of stmt.specifiers) {
      const imported = spec.type === "ImportSpecifier" ? (spec.imported.name ?? spec.imported.value) : null;
      if (V2_ONLY_EXPORTS.has(imported)) found.push({ line, message: `${imported} from @heroui` });
    }
  }
  const ownWrapper = (wrapper) => file === `${HEROUI_WRAPPER_DIR}${wrapper}.tsx`;
  let firstColumnLine = null;
  let hasRowHeader = false;
  traverse.default(module.ast, {
    noScope: true,
    JSXText(nodePath) {
      const text = nodePath.node.value.trim().replace(/\s+/g, " ");
      if (!NOTHING_HERE.test(text) || file === EMPTY_STATE_FILE || !file.startsWith("apps/web/")) return;
      found.push({
        line: nodePath.node.loc.start.line,
        message: `"${text.slice(0, 40)}" written by hand: use EmptyState (components/shared/EmptyState.tsx), size="line" for words alone`,
      });
    },
    JSXElement(nodePath) {
      found.push(...buttonDrift(nodePath, module, file));
      if (heroTag(nodePath.node.openingElement.name, module, new Map()) === "Tooltip") {
        found.push(...invalidTooltipTriggers(nodePath.node, module));
      }
    },
    JSXOpeningElement(nodePath) {
      if (isUnlabelledIconButton(nodePath.node, module)) {
        found.push({
          line: nodePath.node.loc.start.line,
          message: "isIconOnly button without aria-label: its icon is aria-hidden, so it has no name",
        });
      }
      const tag = heroTag(nodePath.node.name, module, new Map());
      if (!tag) return;
      const line = nodePath.node.loc.start.line;
      if (tag === "Table.Column") {
        firstColumnLine ??= line;
        hasRowHeader ||= nodePath.node.attributes.some(
          (a) => a.type === "JSXAttribute" && a.name.name === "isRowHeader",
        );
      }
      const wrapper = REQUIRED_WRAPPERS.get(tag);
      if (wrapper && !ownWrapper(wrapper)) {
        found.push({ line, message: `<${tag}>: use ${wrapper} (components/shared/${wrapper}.tsx)` });
      }
      if (PART_CONTROLS.has(tag) && nodePath.node.selfClosing) {
        found.push({ line, message: `<${tag} />: render its ${tag}.Control, or it draws nothing` });
      } else if (PART_CONTROLS.has(tag) && !rendersPart(nodePath.parentPath, `${tag}.Control`, module)) {
        found.push({ line, message: `<${tag}>: render its ${tag}.Control, or only its label draws` });
      }
      for (const attr of nodePath.node.attributes) {
        if (attr.type !== "JSXAttribute") continue;
        const name = attr.name.name;
        if (COLLAPSING_PARTS.has(tag) && name === "className") {
          const spacing = classStrings(module, attr.value, []).flatMap((c) =>
            c.split(/\s+/).filter((token) => BOX_SPACING.test(utilityOf(token))),
          );
          if (spacing.length > 0) {
            found.push({
              line,
              message: `<${tag} className="${spacing.join(" ")}">: it keeps this when collapsed; put it on an element inside the panel`,
            });
          }
        }
        if (BLOCK_PARTS.has(tag) && name === "className") {
          const utilities = classStrings(module, attr.value, []).flatMap((c) => c.split(/\s+/).map(utilityOf));
          const gap = utilities.find((u) => u.startsWith("gap-"));
          if (gap && !utilities.some((u) => LAYS_OUT_CHILDREN.test(u))) {
            found.push({ line, message: `<${tag} className="${gap}">: the gap does nothing on a plain block; add flex flex-col` });
          }
        }
        if ((tag === "Button" && V2_BUTTON_PROPS.has(name)) || V2_ANY_PROPS.has(name)) {
          found.push({ line, message: `<${tag} ${name}>: a v2 prop v3 does not read` });
        }
        if (name !== "variant") continue;
        for (const value of attrStringValues(module, attr).filter((v) => V2_VARIANTS.has(v))) {
          found.push({ line, message: `<${tag} variant="${value}">: a v2 variant v3 does not have` });
        }
      }
    },
  });
  if (firstColumnLine !== null && !hasRowHeader) {
    found.push({
      line: firstColumnLine,
      message: "<Table.Column>: mark one column isRowHeader, or the table throws at render",
    });
  }
  return found;
}
