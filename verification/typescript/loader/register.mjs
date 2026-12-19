/**
 * Node module hooks the checker runs under (node --import ./loader/register.mjs).
 *
 * TLA-ts resolves a model's imports through Node's own resolution, which chains to these
 * hooks, so the GAIA modules named below load a stand-in instead of one import. Each entry
 * serves only the importers listed for it; any other importer gets the real module, which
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
];

const MAPPED = new Map();
for (const { specifier, file, importers } of STAND_INS) {
  const url = new URL(`../${file}`, import.meta.url).href;
  for (const importer of importers) {
    MAPPED.set(`${new URL(importer, REPO).href}\n${specifier}`, url);
  }
}

registerHooks({
  resolve(specifier, context, next) {
    const url = MAPPED.get(`${context.parentURL}\n${specifier}`);
    return url === undefined ? next(specifier, context) : { url, shortCircuit: true };
  },
});
