/**
 * Regenerates `src/pages/marketing/homeIcons.ts` from GAIA's solid-rounded
 * icon package. The home port draws these glyphs itself so the package stays
 * free of React; rerun this instead of pasting paths by hand.
 *
 *   node packages/effect-ui/scripts/gen-home-icons.mjs
 */
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../..",
);
const PACKAGE = path.join(
  ROOT,
  "apps/web/node_modules/@theexperiencecompany/gaia-icons/dist/solid-rounded",
);
const OUT = path.join(
  ROOT,
  "packages/effect-ui/src/pages/marketing/homeIcons.ts",
);

const NAMES = [
  "AlarmClockIcon",
  "ArrowLeft02Icon",
  "ArrowRight01Icon",
  "ArrowRight02Icon",
  "ArrowUp02Icon",
  "Brain02Icon",
  "BubbleChatAddIcon",
  "CheckListIcon",
  "CheckmarkCircle02Icon",
  "CircleArrowRight02Icon",
  "ConnectIcon",
  "MessageMultiple02Icon",
  "MoreVerticalIcon",
  "NotificationIcon",
  "PencilEdit02Icon",
  "PinIcon",
  "PlayIcon",
  "PlusSignIcon",
  "RedoIcon",
  "SearchIcon",
  "SidebarLeft01Icon",
  "SidebarRight01Icon",
  "StarAward01Icon",
  "TaskDailyIcon",
  "ToolsIcon",
  "WorkflowCircle03Icon",
  "WorkflowCircle06Icon",
  "ZapIcon",
];

const PATH_PATTERN = /jsx\("path", \{ d: "([^"]+)"([^}]*)\}/g;

async function extract(name) {
  const file = path.join(PACKAGE, `${name.slice(0, -"Icon".length)}.js`);
  const source = await readFile(file, "utf8");
  const paths = [];
  for (const match of source.matchAll(PATH_PATTERN)) {
    const [, d, rest] = match;
    const fillRule = rest.includes('fillRule: "evenodd"') ? "evenodd" : null;
    paths.push({ d, fillRule });
  }
  if (paths.length === 0) throw new Error(`no path data for ${name}`);
  return paths;
}

const entries = [];
for (const name of NAMES) {
  entries.push({ name, paths: await extract(name) });
}

const union = entries.map(({ name }) => `  | "${name}"`).join("\n");

const records = entries
  .map(({ name, paths }) => {
    const body = paths
      .map(
        ({ d, fillRule }) =>
          `    { d: "${d}"${fillRule === null ? "" : `, fillRule: "${fillRule}"`} },`,
      )
      .join("\n");
    return `  ${name}: [\n${body}\n  ],`;
  })
  .join("\n");

const output = `/**
 * Icon data for \`/\`, generated from GAIA's \`@icons\` solid-rounded set by
 * \`packages/effect-ui/scripts/gen-home-icons.mjs\`. Every glyph the landing page
 * draws itself is here; the rest are images or inline SVGs in the page.
 *
 * Do not edit by hand: rerun the generator.
 */

/** One SVG child of a glyph. GAIA icons are paths on a 24x24 grid. */
export interface HomeGlyphPath {
  readonly d: string;
  readonly fillRule?: "evenodd" | "nonzero";
}

export type HomeGlyphName =
${union};

export const HOME_GLYPHS: Record<HomeGlyphName, readonly HomeGlyphPath[]> = {
${records}
};
`;

await writeFile(OUT, output);
console.log(`wrote ${OUT} (${entries.length} glyphs)`);
