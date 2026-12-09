import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { PassThrough } from "node:stream";
import { beforeEach, describe, expect, it, vi } from "vitest";

const {
  execa,
  findInstallRoot,
  pendingUpgrades,
  startServices,
  stopWriters,
  updateConfig,
} = vi.hoisted(() => ({
  execa: vi.fn(),
  findInstallRoot: vi.fn(),
  pendingUpgrades: vi.fn(),
  startServices: vi.fn(),
  stopWriters: vi.fn(),
  updateConfig: vi.fn(),
}));
vi.mock("execa", () => ({ execa }));
vi.mock("../../src/lib/docker.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/docker.js")>()),
  isDockerRunning: async () => true,
}));
vi.mock("../../src/lib/install-root.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/install-root.js")>()),
  findInstallRoot,
}));
vi.mock("../../src/lib/service-starter.js", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("../../src/lib/service-starter.js")
  >()),
  startServices,
}));

vi.mock("../../src/upgrades/runner.js", () => ({
  pendingUpgrades,
  stopWriters,
  upgradeInstall: (repoPath: string) => ({ repoPath }),
}));
vi.mock("../../src/lib/config.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/config.js")>()),
  updateConfig,
}));

import { runRestore } from "../../src/commands/restore/flow.js";
import { backupFileSet } from "../../src/lib/backup-files.js";

const STAMP = "2026-10-14T09-30-05Z";

const report = () => ({
  onPart: vi.fn(),
  onRestart: vi.fn(),
});

let install: string;
let backups: string;

beforeEach(() => {
  install = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-install-"));
  fs.mkdirSync(path.join(install, "infra", "docker"), { recursive: true });
  fs.writeFileSync(
    path.join(install, "infra", "docker", "docker-compose.selfhost.yml"),
    "",
  );
  fs.mkdirSync(path.join(install, "apps", "api"), { recursive: true });
  fs.writeFileSync(
    path.join(install, "apps", "api", ".env"),
    "INSTANCE_SECRET=fresh\n",
  );
  backups = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-backups-"));
  findInstallRoot.mockReturnValue(install);
  startServices.mockReset().mockResolvedValue({ startedServices: 9 });
  pendingUpgrades.mockReset().mockResolvedValue([]);
  stopWriters.mockReset().mockResolvedValue(undefined);
  updateConfig.mockReset();
  execa.mockReset().mockResolvedValue({ exitCode: 0 });
});

describe("gaia restore", () => {
  it("restarts the stack the way gaia start does, so the restored settings load", async () => {
    const files = backupFileSet(backups, STAMP);
    fs.writeFileSync(files.apiEnvFile, "INSTANCE_SECRET=original\n");

    await runRestore({ fromDir: backups }, report());

    expect(startServices).toHaveBeenCalledOnce();
    expect(startServices.mock.calls[0]?.slice(0, 2)).toEqual([
      install,
      "selfhost",
    ]);
  });

  it("a dry run restarts nothing", async () => {
    fs.writeFileSync(backupFileSet(backups, STAMP).apiEnvFile, "x\n");

    await runRestore({ fromDir: backups, dryRun: true }, report());

    expect(startServices).not.toHaveBeenCalled();
  });

  it("needs no upgrade bookkeeping: the dump carries its own upgrade record, so restore only loads it", async () => {
    const files = backupFileSet(backups, STAMP);
    fs.writeFileSync(files.postgresFile, "dump");
    // psql reads the dump from its stdin.
    execa.mockImplementation(() =>
      Object.assign(Promise.resolve({ exitCode: 0 }), {
        stdin: new PassThrough(),
      }),
    );

    const outcome = await runRestore({ fromDir: backups }, report());

    // Clear the schema, load the dump: no other SQL, so nothing touches upgrade_steps besides the dump.
    const psqlCalls = execa.mock.calls.filter(([, args]) =>
      (args as string[]).includes("psql"),
    );
    expect(psqlCalls).toHaveLength(2);
    expect(JSON.stringify(execa.mock.calls)).not.toContain("upgrade_steps");
    expect(updateConfig).not.toHaveBeenCalled();
    expect(outcome.pendingUpgrades).toEqual([]);
    expect(startServices).toHaveBeenCalledOnce();
  });

  it("leaves GAIA's server stopped, unstarted, when the restored data predates an upgrade step", async () => {
    fs.writeFileSync(backupFileSet(backups, STAMP).apiEnvFile, "x\n");
    pendingUpgrades.mockResolvedValue([{ label: "Moving to PostgreSQL" }]);

    const outcome = await runRestore({ fromDir: backups }, report());

    expect(outcome.pendingUpgrades).toEqual(["Moving to PostgreSQL"]);
    expect(stopWriters).toHaveBeenCalledOnce();
    expect(startServices).not.toHaveBeenCalled();
  });

  it("refuses a backup taken before PostgreSQL, naming gaia update, before touching anything", async () => {
    const files = backupFileSet(backups, STAMP);
    fs.writeFileSync(files.apiEnvFile, "INSTANCE_SECRET=original\n");
    fs.writeFileSync(path.join(backups, `mongo-${STAMP}.gz`), "dump");

    await expect(runRestore({ fromDir: backups }, report())).rejects.toThrow(
      /before GAIA moved to PostgreSQL[\s\S]*'gaia update'/,
    );

    expect(execa).not.toHaveBeenCalled();
    expect(startServices).not.toHaveBeenCalled();
    expect(
      fs.readFileSync(path.join(install, "apps", "api", ".env"), "utf-8"),
    ).toBe("INSTANCE_SECRET=fresh\n");
  });
});
