import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";

/**
 * The Tailwind utilities a rendered page uses that none of its stylesheets define.
 *
 * Tailwind emits a class only when a file its `@source` lines name contains it,
 * so an element rendered from an unlisted file ships unstyled with a green
 * build. Whether a class is a utility is Tailwind's own answer, compiled against
 * base.css's theme, so component and marker classes need no list here.
 */
const BASE_CSS = path.resolve(import.meta.dirname, "../../app/styles/base.css");

// Tailwind and PostCSS are the web app's dependencies, so resolve them from
// the app package rather than this support file.
const webRequire = createRequire(
  path.resolve(import.meta.dirname, "../../package.json"),
);

interface CssNode {
  type: string;
  selector?: string;
}

type Postcss = (plugins: unknown[]) => {
  process(
    css: string,
    options: { from: string },
  ): Promise<{ root: { nodes: CssNode[] } }>;
};

const postcss = webRequire("postcss") as Postcss;
const tailwind = webRequire("@tailwindcss/postcss") as (options: {
  base: string;
  optimize: boolean;
}) => unknown;

const IDENT = String.raw`(?:\\[0-9a-fA-F]{1,6} ?|\\.|[\w-]|\P{ASCII})+`;
const CLASS = new RegExp(String.raw`\.(${IDENT})`, "gu");
const LONE_CLASS = new RegExp(String.raw`^\.(${IDENT})$`, "u");
const ESCAPE = /\\([0-9a-fA-F]{1,6}) ?|\\(.)/gu;

function unescapeIdent(ident: string): string {
  return ident.replace(ESCAPE, (_, hex: string | undefined, char: string) =>
    hex ? String.fromCodePoint(Number.parseInt(hex, 16)) : char,
  );
}

const QUOTED = /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/gu;

/** The class names a selector mentions, unescaped; a dot inside a quoted attribute value is not one. */
export function classesIn(selector: string): string[] {
  return [...selector.replace(QUOTED, '""').matchAll(CLASS)].map(([, ident]) =>
    unescapeIdent(ident),
  );
}

// base.css is static within a worker process, so memoize per-candidate lookup
// to avoid recompiling Tailwind across every route in styled-routes.e2e.ts.
const resolvedUtilities = new Map<string, boolean>();

/** The candidates Tailwind emits a rule for under base.css's theme, variants and plugins. */
export async function tailwindUtilities(
  candidates: string[],
): Promise<Set<string>> {
  const unseen = [...new Set(candidates)].filter(
    (candidate) => !resolvedUtilities.has(candidate),
  );
  if (unseen.length > 0) {
    const dir = mkdtempSync(path.join(tmpdir(), "tw-candidates-"));
    try {
      const scanned = path.join(dir, "candidates.html");
      writeFileSync(scanned, unseen.join("\n"));
      const probe = [
        `@reference "${BASE_CSS}";`,
        `@source "${scanned}";`,
        "@tailwind utilities;",
      ].join("\n");
      const { root } = await postcss([
        tailwind({ base: dir, optimize: false }),
      ]).process(probe, { from: path.join(dir, "probe.css") });
      // Unoptimized, a utility is one top-level rule on its own class, its variants nested inside.
      const emitted = new Set<string>();
      for (const node of root.nodes) {
        const lone =
          node.type === "rule" && LONE_CLASS.exec(node.selector ?? "");
        if (lone) emitted.add(unescapeIdent(lone[1]));
      }
      for (const candidate of unseen) {
        resolvedUtilities.set(candidate, emitted.has(candidate));
      }
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
  return new Set(
    candidates.filter((candidate) => resolvedUtilities.get(candidate)),
  );
}

/** What a loaded page rendered: every class on an element, and every style rule's selector. */
export interface RenderedStyles {
  classes: string[];
  selectors: string[];
}

/** The rendered classes that are Tailwind utilities and that no selector on the page mentions. */
export async function unstyledUtilities({
  classes,
  selectors,
}: RenderedStyles): Promise<string[]> {
  const styled = new Set(selectors.flatMap(classesIn));
  const unstyled = classes.filter((name) => !styled.has(name));
  const utilities = await tailwindUtilities(unstyled);
  return unstyled
    .filter((name) => utilities.has(name))
    .sort((a, b) => a.localeCompare(b));
}
