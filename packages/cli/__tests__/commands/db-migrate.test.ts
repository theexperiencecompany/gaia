import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GaiaConfig } from "../../src/lib/config.js";

const {
  config,
  dockerVolumeExists,
  execa,
  findInstallRoot,
  getComposeProjectContainers,
  runCommand,
} = vi.hoisted(() => ({
  config: { current: null as Partial<GaiaConfig> | null },
  dockerVolumeExists: vi.fn(),
  execa: vi.fn(),
  findInstallRoot: vi.fn(),
  getComposeProjectContainers: vi.fn(),
  runCommand: vi.fn(),
}));
vi.mock("execa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("execa")>()),
  execa,
}));
vi.mock("../../src/lib/child-process.js", () => ({ runCommand }));
vi.mock("../../src/lib/docker.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/docker.js")>()),
  dockerVolumeExists,
  getComposeProjectContainers,
}));
vi.mock("../../src/lib/docker-access.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/docker-access.js")>()),
  getDockerAccess: async () => "ready",
}));
vi.mock("../../src/lib/install-root.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/install-root.js")>()),
  findInstallRoot,
}));
vi.mock("../../src/lib/config.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/config.js")>()),
  readConfig: () => config.current,
  updateConfig: (partial: Partial<GaiaConfig>) => {
    config.current = { ...config.current, ...partial };
  },
}));
vi.mock("../../src/lib/flow-utils.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/flow-utils.js")>()),
  delay: async () => undefined,
}));

import {
  LEGACY_MONGO_VOLUME,
  type MigratePart,
  runDbMigrate,
  SOURCE_CONTAINER,
  SOURCE_IMAGE,
  SOURCE_URI_ENV,
  TRANSFER_COMMAND,
  TRANSFER_SERVICE,
  WRITER_SERVICES,
} from "../../src/commands/db/flow.js";

type Call = { args: string[]; env?: Record<string, string> };

let install: string;
let calls: Call[];
let parts: MigratePart[];

/** The docker command each call ran, without the compose file and env-file flags. */
function verbs(): string[] {
  return calls.map(({ args }) => {
    if (args[0] !== "compose") return args.slice(0, 2).join(" ");
    const verb = args.findIndex((a) => a === "stop" || a === "run");
    return `compose ${args[verb]}`;
  });
}

function transferCall(): Call | undefined {
  return calls.find(
    ({ args }) => args[0] === "compose" && args.includes(TRANSFER_SERVICE),
  );
}

const migrate = () => runDbMigrate({ onPart: (id) => parts.push(id) });

beforeEach(() => {
  install = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-install-"));
  const selfhost = path.join(install, "packages", "cli", "selfhost");
  fs.mkdirSync(selfhost, { recursive: true });
  fs.writeFileSync(path.join(selfhost, "docker-compose.selfhost.yml"), "");
  fs.writeFileSync(path.join(install, "gaia-selfhost.json"), "{}");
  findInstallRoot.mockReturnValue(install);
  config.current = null;
  calls = [];
  parts = [];
  dockerVolumeExists.mockReset().mockResolvedValue(true);
  getComposeProjectContainers
    .mockReset()
    .mockResolvedValue([{ service: "postgres", state: "running" }]);
  execa.mockReset().mockResolvedValue({ stdout: "mongod log line" });
  runCommand
    .mockReset()
    .mockImplementation(
      async (
        _cmd: string,
        args: string[],
        options: { env?: Record<string, string> },
      ) => {
        calls.push({ args, env: options.env });
      },
    );
});

describe("gaia db migrate", () => {
  it("stops the writers, opens the old volume, runs db-transfer against it, then removes the temporary MongoDB", async () => {
    const outcome = await migrate();

    expect(outcome).toEqual({ kind: "migrated", repoPath: install });
    expect(verbs()).toEqual([
      "compose stop",
      "rm --force",
      "run --detach",
      "exec gaia-selfhost-mongo-source",
      "exec --env",
      "compose run",
      "rm --force",
    ]);
    expect(calls[0]?.args.slice(-WRITER_SERVICES.length)).toEqual(
      WRITER_SERVICES,
    );
    const source = calls[2]?.args ?? [];
    expect(source).toContain(`${LEGACY_MONGO_VOLUME}:/data/db`);
    expect(source).toContain("gaia-selfhost_gaia_network");
    expect(source.at(-1)).toBe(SOURCE_IMAGE);
    const transfer = transferCall();
    expect(transfer?.args.slice(-1 - TRANSFER_COMMAND.length)).toEqual([
      TRANSFER_SERVICE,
      ...TRANSFER_COMMAND,
    ]);
    // The URI, which carries the reader's password, travels in the environment, never on the command line.
    expect(transfer?.args).toContain(SOURCE_URI_ENV);
    expect(transfer?.args.join(" ")).not.toContain("mongodb://");
    expect(transfer?.env?.[SOURCE_URI_ENV]).toMatch(
      new RegExp(
        `^mongodb://gaia-migrate:[0-9a-f]{48}@${SOURCE_CONTAINER}:27017/\\?authSource=admin$`,
      ),
    );
    expect(parts).toEqual(["stop", "source", "transfer"]);
    expect(config.current?.legacyDataMigratedAt).toBeTruthy();
  });

  it("removes the temporary MongoDB and keeps the server stopped when the transfer fails", async () => {
    runCommand.mockImplementation(async (_cmd: string, args: string[]) => {
      calls.push({ args });
      if (args.includes(TRANSFER_SERVICE))
        throw new Error(
          "Command failed with code 127:\ndb-transfer: not found",
        );
    });

    await expect(migrate()).rejects.toThrow(
      "Your data wasn't moved into PostgreSQL: Command failed with code 127:\ndb-transfer: not found\nGAIA's server stays stopped",
    );
    expect(verbs().at(-1)).toBe("rm --force");
    expect(verbs().filter((v) => v === "compose stop")).toHaveLength(1);
    expect(config.current?.legacyDataMigratedAt).toBeUndefined();
  });

  it("says why when the old data never opens, with mongod's last log lines, and still removes the container", async () => {
    runCommand.mockImplementation(async (_cmd: string, args: string[]) => {
      calls.push({ args });
      if (args[0] === "exec" && args.includes("db.adminCommand({ ping: 1 })"))
        throw new Error("Command failed with code 1:\nECONNREFUSED");
    });

    await expect(migrate()).rejects.toThrow(
      /the old MongoDB data didn't open within 60s \(Command failed with code 1:\)\. Its last log lines:\nmongod log line/,
    );
    expect(transferCall()).toBeUndefined();
    expect(verbs().at(-1)).toBe("rm --force");
  });

  it("does nothing on an install that never had MongoDB data", async () => {
    dockerVolumeExists.mockResolvedValue(false);

    await expect(migrate()).resolves.toEqual({ kind: "nothing-to-migrate" });
    expect(calls).toEqual([]);
  });

  it("says when the data was already moved instead of copying it twice", async () => {
    config.current = { legacyDataMigratedAt: "2026-12-01T10:00:00.000Z" };

    await expect(migrate()).resolves.toEqual({
      kind: "already-migrated",
      at: "2026-12-01T10:00:00.000Z",
    });
    expect(calls).toEqual([]);
  });

  it("refuses before stopping anything when PostgreSQL is not running", async () => {
    getComposeProjectContainers.mockResolvedValue([]);

    await expect(migrate()).rejects.toThrow(
      "GAIA's database isn't running, so the data can't be moved into it.\nStart it with 'gaia start', then try again.",
    );
    expect(calls).toEqual([]);
  });
});
