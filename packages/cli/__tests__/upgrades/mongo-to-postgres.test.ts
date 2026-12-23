import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { dockerVolumeExists, execa, readComposeServices, runCommand } =
  vi.hoisted(() => ({
    dockerVolumeExists: vi.fn(),
    execa: vi.fn(),
    readComposeServices: vi.fn(),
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
}));
vi.mock("../../src/lib/pull-size.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/pull-size.js")>()),
  readComposeServices,
}));
vi.mock("../../src/lib/flow-utils.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/flow-utils.js")>()),
  delay: async () => undefined,
}));

import {
  LEGACY_MONGO_VOLUME,
  mongoToPostgres,
  SOURCE_CONTAINER,
  SOURCE_IMAGE,
  SOURCE_URI_ENV,
  TOOL_IMAGE,
  TOOL_SERVICE,
} from "../../src/upgrades/steps/mongo-to-postgres.js";
import type { UpgradeInstall } from "../../src/upgrades/upgrades.types.js";

type Call = { args: string[]; env?: Record<string, string> };

let install: UpgradeInstall;
let calls: Call[];

/** The docker command each call ran, without the compose file and env-file flags. */
function verbs(): string[] {
  return calls.map(({ args }) => {
    if (args[0] !== "compose") return args.slice(0, 2).join(" ");
    return `compose ${args[args.indexOf(TOOL_SERVICE) + 1]}`;
  });
}

function toolCall(tool: string): Call | undefined {
  return calls.find(({ args }) => args[0] === "compose" && args.includes(tool));
}

beforeEach(() => {
  const repoPath = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-install-"));
  install = {
    repoPath,
    dockerDir: path.join(repoPath, "packages", "cli", "selfhost"),
    composeArgs: ["-f", "docker-compose.selfhost.yml"],
    build: false,
    version: "v1.4.0",
  };
  calls = [];
  dockerVolumeExists.mockReset().mockResolvedValue(true);
  readComposeServices
    .mockReset()
    .mockResolvedValue({ postgres: {}, "gaia-backend": {}, migrate: {} });
  // No old-release MongoDB is running unless a test says so.
  execa
    .mockReset()
    .mockImplementation(async (_cmd: string, args: string[]) => ({
      stdout: args[0] === "ps" ? "" : "mongod log line",
    }));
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

describe("moving a MongoDB-era install's data into PostgreSQL", () => {
  it("is needed when the old volume is still here and the install's release runs without MongoDB", async () => {
    await expect(mongoToPostgres.needed(install)).resolves.toBe(true);
    expect(dockerVolumeExists).toHaveBeenCalledWith(LEGACY_MONGO_VOLUME);
  });

  it("is not needed on an install that never had MongoDB data", async () => {
    dockerVolumeExists.mockResolvedValue(false);

    await expect(mongoToPostgres.needed(install)).resolves.toBe(false);
  });

  it("is not needed while the install still runs a MongoDB release, whose server reads that volume", async () => {
    readComposeServices.mockResolvedValue({ mongo: {}, "gaia-backend": {} });

    await expect(mongoToPostgres.needed(install)).resolves.toBe(false);
  });

  it("opens the old volume, runs db-transfer against it with its report on the host, then removes the temporary MongoDB", async () => {
    await mongoToPostgres.run(install);

    expect(verbs()).toEqual([
      `pull ${TOOL_IMAGE}`,
      "rm --force",
      "run --detach",
      "exec gaia-selfhost-mongo-source",
      "exec --env",
      "compose python",
      "compose db-transfer",
      "rm --force",
    ]);
    const source = calls[2]?.args ?? [];
    expect(source).toContain(`${LEGACY_MONGO_VOLUME}:/data/db`);
    expect(source).toContain("gaia-selfhost_gaia_network");
    expect(source.at(-1)).toBe(SOURCE_IMAGE);
    const transfer = toolCall("db-transfer");
    // The URI, which carries the reader's password, travels in the environment, never on the command line.
    expect(transfer?.args).toContain(SOURCE_URI_ENV);
    expect(transfer?.args.join(" ")).not.toContain("mongodb://");
    expect(transfer?.env?.[SOURCE_URI_ENV]).toMatch(
      new RegExp(
        `^mongodb://gaia-migrate:[0-9a-f]{48}@${SOURCE_CONTAINER}:27017/\\?authSource=admin$`,
      ),
    );
    const reports = path.join(
      install.repoPath,
      "upgrade-reports",
      mongoToPostgres.id,
    );
    expect(transfer?.args).toContain(`${reports}:/var/lib/gaia/upgrade-report`);
    expect(fs.statSync(reports).isDirectory()).toBe(true);
  });

  it("runs every command in the last build that knew both databases, before this release changes the tables", async () => {
    await mongoToPostgres.run(install);
    await mongoToPostgres.verify(install);

    const tools = calls.filter(({ args }) => args[0] === "compose");
    expect(tools).toHaveLength(3);
    for (const { env } of tools) {
      expect(`${env?.GAIA_API_IMAGE}:${env?.GAIA_VERSION}`).toBe(TOOL_IMAGE);
    }
    expect(mongoToPostgres.runsBeforeSchema).toBe(true);
  });

  it("stops the old release's own MongoDB first, which still holds the volume's lock after the file swap", async () => {
    execa.mockImplementation(async (_cmd: string, args: string[]) => ({
      stdout: args[0] === "ps" ? "0ld5e1fh05t\n" : "",
    }));

    await mongoToPostgres.run(install);

    const lookup = execa.mock.calls.find(([, args]) => args[0] === "ps");
    expect(lookup?.[1]).toEqual(
      expect.arrayContaining([
        "label=com.docker.compose.project=gaia-selfhost",
        "label=com.docker.compose.service=mongo",
      ]),
    );
    const order = verbs();
    expect(order.indexOf("stop 0ld5e1fh05t")).toBeGreaterThanOrEqual(0);
    expect(order.indexOf("stop 0ld5e1fh05t")).toBeLessThan(
      order.indexOf("run --detach"),
    );
  });

  it("verifies with db-verify against the transfer's report, through the same temporary MongoDB", async () => {
    await mongoToPostgres.verify(install);

    expect(verbs()).toEqual([
      "rm --force",
      "run --detach",
      "exec gaia-selfhost-mongo-source",
      "exec --env",
      "compose db-verify",
      "rm --force",
    ]);
    const verify = toolCall("db-verify")?.args ?? [];
    expect(verify.slice(verify.indexOf("db-verify"))).toEqual([
      "db-verify",
      "--transfer-report",
      "/var/lib/gaia/upgrade-report/transfer-report.json",
      "--report",
      "/var/lib/gaia/upgrade-report/verify-report.json",
    ]);
  });

  it("names the host file listing the differences when verify finds any", async () => {
    runCommand.mockImplementation(async (_cmd: string, args: string[]) => {
      calls.push({ args });
      if (args.includes("db-verify"))
        throw new Error(
          "Command failed with code 1:\nverify failed: 3 differences",
        );
    });

    await expect(mongoToPostgres.verify(install)).rejects.toThrow(
      /^PostgreSQL doesn't hold exactly what MongoDB did: Command failed with code 1:\nverify failed: 3 differences\nThe differences are listed in .*upgrade-reports\/mongo-to-postgres\/verify-report\.json$/,
    );
    expect(verbs().at(-1)).toBe("rm --force");
  });

  it("removes the temporary MongoDB when the transfer fails", async () => {
    runCommand.mockImplementation(async (_cmd: string, args: string[]) => {
      calls.push({ args });
      if (args.includes("db-transfer"))
        throw new Error(
          "Command failed with code 127:\ndb-transfer: not found",
        );
    });

    await expect(mongoToPostgres.run(install)).rejects.toThrow(
      "Command failed with code 127:\ndb-transfer: not found",
    );
    expect(verbs().at(-1)).toBe("rm --force");
  });

  it("says why when the old data never opens, with mongod's last log lines, and still removes the container", async () => {
    runCommand.mockImplementation(async (_cmd: string, args: string[]) => {
      calls.push({ args });
      if (args[0] === "exec" && args.includes("db.adminCommand({ ping: 1 })"))
        throw new Error("Command failed with code 1:\nECONNREFUSED");
    });

    await expect(mongoToPostgres.run(install)).rejects.toThrow(
      /the old MongoDB data didn't open within 60s \(Command failed with code 1:\)\. Its last log lines:\nmongod log line/,
    );
    expect(toolCall("db-transfer")).toBeUndefined();
    expect(verbs().at(-1)).toBe("rm --force");
  });
});
