/**
 * Node module hooks the checker runs under (node --import ./loader/register.mjs).
 *
 * TLA-ts resolves a model's imports through Node's own resolution, which chains to these
 * hooks, so the GAIA modules named below load a stand-in instead of one import. Each entry
 * serves only the importers listed for it (a path ending in / lists every file under it); any other importer gets the real module, which
 * TLA-ts refuses loudly if it cannot run it. Each shim replaces a builtin or library with
 * exactly the calls GAIA makes, for work no model checks; its header says why.
 *
 * Only builtins and packages can be mapped: TLA-ts reads a GAIA file's types where its own
 * tsconfig resolves them and refuses a GAIA module Node loads from elsewhere. The @/ aliases
 * need no hook: tsconfig paths resolve them.
 */
import { registerHooks } from "node:module";

const REPO = new URL("../../../", import.meta.url);
const BOT_UTILS = "libs/shared/ts/src/bots/utils";
const DESKTOP_MAIN = "apps/desktop/src/main";

const STAND_INS = [
  {
    specifier: "node:crypto",
    file: "shims/node-crypto.ts",
    importers: [`${BOT_UTILS}/logger.ts`, `${BOT_UTILS}/wide-events.ts`],
  },
  {
    specifier: "node:async_hooks",
    file: "shims/node-async-hooks.ts",
    importers: [`${BOT_UTILS}/wide-events.ts`],
  },
  {
    specifier: "electron",
    file: "shims/electron.ts",
    importers: [`${DESKTOP_MAIN}/`],
  },
  {
    specifier: "electron-updater",
    file: "shims/electron-updater.ts",
    importers: [`${DESKTOP_MAIN}/updater.ts`],
  },
];

const MAPPED = new Map();
const MAPPED_UNDER = [];
for (const { specifier, file, importers } of STAND_INS) {
  const url = new URL(`../${file}`, import.meta.url).href;
  for (const importer of importers) {
    const importerUrl = new URL(importer, REPO).href;
    if (importer.endsWith("/")) MAPPED_UNDER.push({ specifier, folder: importerUrl, url });
    else MAPPED.set(`${importerUrl}\n${specifier}`, url);
  }
}

const standInFor = (specifier, parentURL) =>
  MAPPED.get(`${parentURL}\n${specifier}`) ??
  MAPPED_UNDER.find(
    (entry) => entry.specifier === specifier && parentURL?.startsWith(entry.folder),
  )?.url;

registerHooks({
  resolve(specifier, context, next) {
    const url = standInFor(specifier, context.parentURL);
    return url === undefined ? next(specifier, context) : { url, shortCircuit: true };
  },
});
