// The regenerate-and-diff gates over committed generated files: each one
// rebuilds its artifacts from their source of truth, then fails when the tree
// differs from what is committed, which catches a missed `mise <task>`.
// `--write` regenerates without the diff, and is what each mise task runs.
// Reached through `checks.mjs api-schema | analytics-catalog |
// cli-config-schema | deploy-templates | link-constants |
// openui-prompts`; never run directly.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const OPENAPI_JSON = "apps/api/openapi.json";
const GENERATED_TYPES = "libs/shared/ts/src/api/generated/schema.d.ts";
const ANALYTICS_GENERATED_DIR = "libs/shared/ts/src/analytics/generated";
const CLI_CONFIG_SCHEMA = "packages/cli/src/lib/api-config-schema.generated.json";
const LINK_CONSTANTS = [
  "apps/usercontent-worker/src/link-constants.generated.json",
  "packages/cli/src/lib/link-constants.generated.json",
];
// The web's copy is a module, not JSON: `as const` keeps each value its literal
// type (an access level, a denial code), which a JSON import widens to string.
const WEB_LINK_CONSTANTS =
  "apps/web/src/features/short-links/link-constants.generated.ts";
const SELFHOST_CADDYFILE = "packages/cli/selfhost/Caddyfile";
const OPENUI_PROMPTS = [
  "apps/api/app/agents/prompts/openui_generated.txt",
  "apps/api/app/agents/prompts/artifacts",
];
const DEPLOY_TEMPLATES = [
  "deploy/coolify/gaia.yaml",
  "render.yaml",
  "deploy/proxy.Dockerfile",
];

const QUIET_ENV = { ...process.env, LOG_LEVEL: "ERROR" };

/**
 * Exit 1 when any of paths differs from the index or is untracked; --write skips the diff.
 * A regeneration already staged is what the commit carries, so a pre-commit run passes it.
 */
function failOnDrift(argv, paths, { drift, ok }) {
  if (argv.includes("--write")) return;
  const dirty = execFileSync("git", ["status", "--porcelain", "--", ...paths], {
    encoding: "utf8",
  })
    .split("\n")
    .filter((line) => line.length > 1 && line[1] !== " ")
    .join("\n");
  if (dirty) {
    console.log(dirty);
    console.error(`❌ ${drift}`);
    process.exit(1);
  }
  console.log(`✅ ${ok}`);
}

function regenerateApiSchema() {
  const opts = { stdio: "inherit" };
  execFileSync(
    "uv",
    [
      "run",
      "--frozen",
      "--project",
      "apps/api",
      "--group",
      "backend",
      "--group",
      "dev",
      "python",
      "apps/api/scripts/export_openapi.py",
    ],
    { ...opts, env: QUIET_ENV },
  );
  // tools/api-codegen is outside the workspace: it needs the JS compiler API
  // (ts.createPrinter), which the native 7.x package does not ship.
  const codegenDir = resolve("tools/api-codegen");
  const override = process.env.GAIA_OPENAPI_TS;
  const codegenBin = override || join(codegenDir, "node_modules", ".bin", "openapi-typescript");
  if (!override && !existsSync(codegenBin)) {
    // A root `pnpm install` never reaches it, so a fresh checkout installs it here.
    console.log(`Installing the API codegen toolchain into ${codegenDir}`);
    execFileSync(
      "pnpm",
      ["--dir", codegenDir, "install", "--frozen-lockfile", "--ignore-workspace", "--prefer-offline"],
      opts,
    );
  }
  // The types follow from the document and this generator alone: 9 s of CPU to write the same file.
  const generatedFrom = join(codegenDir, "node_modules", ".cache", "generated-from");
  const isCurrent = () =>
    existsSync(generatedFrom) && readFileSync(generatedFrom, "utf8") === typesDigest(codegenDir);
  if (!override && existsSync(GENERATED_TYPES) && isCurrent()) {
    console.log(`${GENERATED_TYPES} was already generated from this ${OPENAPI_JSON}`);
    return;
  }
  const readFrom = override ? null : digestOf(typesSources(codegenDir));
  execFileSync(
    codegenBin,
    [
      resolve(OPENAPI_JSON),
      "--alphabetize",
      // A field with a default is optional on the wire for a request body; a
      // response-only model marks it required itself (ResponseModel).
      "--default-non-nullable=false",
      // One exported alias per component schema, under the API's own name
      // (`TodoResponse`, not `Schema<"TodoResponse">`): navigable, greppable,
      // and identical to the Pydantic class it came from.
      "--root-types",
      "--root-types-no-schema-prefix",
      "--root-types-keep-casing",
      "--output",
      resolve(GENERATED_TYPES),
    ],
    opts,
  );
  if (!override) {
    // Another run may have replaced the document meanwhile: these types are not from that one.
    if (digestOf(typesSources(codegenDir)) === readFrom) {
      mkdirSync(dirname(generatedFrom), { recursive: true });
      writeFileSync(generatedFrom, typesDigest(codegenDir));
    } else {
      rmSync(generatedFrom, { force: true });
    }
  }
}

/** All the generated types follow from. */
function typesSources(codegenDir) {
  return [
    OPENAPI_JSON,
    join(codegenDir, "package.json"),
    join(codegenDir, "pnpm-lock.yaml"),
    fileURLToPath(import.meta.url),
  ];
}

/** Digest the types beside all they are generated from, so an edit to either side regenerates. */
function typesDigest(codegenDir) {
  return digestOf([GENERATED_TYPES, ...typesSources(codegenDir)]);
}

function digestOf(files) {
  const digest = createHash("sha256");
  for (const file of files) {
    digest.update(createHash("sha256").update(readFileSync(file)).digest());
  }
  return digest.digest("hex");
}

export function cmdApiSchema(argv) {
  regenerateApiSchema();
  failOnDrift(argv, [OPENAPI_JSON, GENERATED_TYPES], {
    drift: "API schema drifted — run `mise api:types` and commit",
    ok: "openapi.json and the generated API types match the routes.",
  });
}

export function cmdAnalyticsCatalog(argv) {
  const opts = { stdio: "inherit" };
  execFileSync(
    "uv",
    [
      "run",
      "--frozen",
      "--project",
      "apps/api",
      "python",
      "-m",
      "shared.py.analytics.codegen",
    ],
    { ...opts, env: QUIET_ENV },
  );
  failOnDrift(argv, [ANALYTICS_GENERATED_DIR], {
    drift: "Analytics catalog drifted — run `mise analytics:types` and commit",
    ok: "The generated analytics event types match the catalog.",
  });
}

export function cmdCliConfigSchema(argv) {
  const schema = execFileSync(
    "uv",
    ["run", "--frozen", "python", "-m", "scripts.dump_config_schema"],
    { cwd: "apps/api", encoding: "utf8", env: QUIET_ENV },
  );
  writeFileSync(CLI_CONFIG_SCHEMA, schema);
  failOnDrift(argv, [CLI_CONFIG_SCHEMA], {
    drift:
      "The CLI config schema drifted from the API settings — run `mise cli:schema` and commit",
    ok: "The CLI config schema matches the API settings.",
  });
}

export function cmdDeployTemplates(argv) {
  execFileSync(
    "uv",
    [
      "run",
      "--frozen",
      "--project",
      "apps/api",
      "python",
      "scripts/ci/lib/deploy_templates.py",
    ],
    { stdio: "inherit" },
  );
  failOnDrift(argv, DEPLOY_TEMPLATES, {
    drift:
      "The deploy templates drifted from the self-host compose file — run `mise deploy:templates` and commit",
    ok: "The deploy templates match the self-host compose file.",
  });
}

/** The Caddyfile lines that spell a link constant; Caddy cannot read the generated JSON. */
function caddyLinkLines({ contentRoute, shortLinkWebRoute }) {
  return [
    `handle ${contentRoute}/* {`,
    `redir https://{$GAIA_SITE_ADDRESS}${shortLinkWebRoute}{uri} 307`,
  ];
}

export function cmdLinkConstants(argv) {
  const json = execFileSync(
    "uv",
    ["run", "--frozen", "python", "-m", "scripts.dump_link_constants"],
    { cwd: "apps/api", encoding: "utf8", env: QUIET_ENV },
  );
  for (const path of LINK_CONSTANTS) writeFileSync(path, json);
  writeFileSync(
    WEB_LINK_CONSTANTS,
    "// Generated by `mise links:constants` from apps/api/scripts/dump_link_constants.py. Do not edit.\n" +
      `export const LINK_CONSTANTS = ${json.trimEnd()} as const;\n`,
  );
  const caddyLines = new Set(
    readFileSync(SELFHOST_CADDYFILE, "utf8")
      .split("\n")
      .map((line) => line.trim()),
  );
  const missing = caddyLinkLines(JSON.parse(json)).filter(
    (line) => !caddyLines.has(line),
  );
  if (missing.length > 0) {
    for (const line of missing) console.log(`  ${SELFHOST_CADDYFILE}: no \`${line}\``);
    console.error(
      "❌ The self-host Caddyfile drifted from apps/api/app/constants/short_links.py — fix those lines",
    );
    process.exit(1);
  }
  failOnDrift(argv, [...LINK_CONSTANTS, WEB_LINK_CONSTANTS], {
    drift:
      "The web's, Worker's or CLI's link constants drifted from the API — run `mise links:constants` and commit",
    ok: "The web, Worker, CLI and Caddyfile link constants match the API.",
  });
}

export function cmdOpenuiPrompts(argv) {
  execFileSync("pnpm", ["exec", "tsx", "scripts/openui/generate-prompts.ts"], {
    stdio: "inherit",
  });
  failOnDrift(argv, OPENUI_PROMPTS, {
    drift:
      "The OpenUI prompts drifted from the component libraries — run `mise openui:prompts` and commit",
    ok: "The OpenUI prompts match the component libraries.",
  });
}
