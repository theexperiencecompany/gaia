import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { PassThrough } from "node:stream";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GaiaConfig } from "../../src/lib/config.js";

const { config, execa, findInstallRoot, runUpgradeSteps, startServices } =
  vi.hoisted(() => ({
    config: { current: null as Partial<GaiaConfig> | null },
    execa: vi.fn(),
    findInstallRoot: vi.fn(),
    runUpgradeSteps: vi.fn(),
    startServices: vi.fn(),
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
  runUpgradeSteps,
  upgradeInstall: (repoPath: string) => ({ repoPath }),
}));
vi.mock("../../src/lib/config.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/config.js")>()),
  readConfig: () => config.current,
  updateConfig: (partial: Partial<GaiaConfig>) => {
    config.current = { ...config.current, ...partial };
  },
}));

import { runRestore } from "../../src/commands/restore/flow.js";
import { backupFileSet } from "../../src/lib/backup-files.js";

const STAMP = "2026-10-14T09-30-05Z";

const report = () => ({
  onPart: vi.fn(),
  onUpgrade: { onPlan: vi.fn(), onPart: vi.fn() },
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
  runUpgradeSteps.mockReset().mockResolvedValue({ applied: [] });
  config.current = null;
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

  it("forgets the upgrades applied after the backup was taken, and reruns them before the restart", async () => {
    const files = backupFileSet(backups, STAMP);
    fs.writeFileSync(files.postgresFile, "dump");
    // psql reads the dump from its stdin.
    execa.mockImplementation(() =>
      Object.assign(Promise.resolve({ exitCode: 0 }), {
        stdin: new PassThrough(),
      }),
    );
    const order: string[] = [];
    runUpgradeSteps.mockImplementation(async () => {
      order.push(`upgrade ${Object.keys(config.current?.upgradeSteps ?? {})}`);
      return { applied: [] };
    });
    startServices.mockImplementation(async () => {
      order.push("start");
      return { startedServices: 9 };
    });
    config.current = {
      upgradeSteps: {
        before: { appliedAt: "2026-10-14T09:00:00.000Z" },
        after: { appliedAt: "2026-10-14T10:00:00.000Z" },
      },
    };

    await runRestore({ fromDir: backups }, report());

    expect(order).toEqual(["upgrade before", "start"]);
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
