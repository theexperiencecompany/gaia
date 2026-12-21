import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppliedUpgrade } from "../../src/upgrades/record.js";

const { rows } = vi.hoisted(() => ({
  rows: { current: {} as Record<string, AppliedUpgrade> },
}));
vi.mock("../../src/upgrades/record.js", () => ({
  readAppliedUpgrades: async () => rows.current,
}));

import { backupFileSet } from "../../src/lib/backup-files.js";
import { assertDataReadableBy } from "../../src/upgrades/applied.js";
import type { UpgradeInstall } from "../../src/upgrades/upgrades.types.js";

let install: UpgradeInstall;
let backups: string;

function writeBackup(stamp: string): void {
  const files = backupFileSet(backups, stamp);
  fs.writeFileSync(files.postgresFile, "dump");
  fs.writeFileSync(files.apiEnvFile, "x\n");
}

beforeEach(() => {
  const repoPath = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-install-"));
  backups = path.join(repoPath, "backups");
  fs.mkdirSync(backups);
  install = {
    repoPath,
    dockerDir: path.join(repoPath, "packages", "cli", "selfhost"),
    composeArgs: [],
    build: false,
    version: "v1.4.0",
  };
  rows.current = {
    "mongo-to-postgres": {
      appliedAt: "2026-12-01T10:00:30.000Z",
      release: "v1.4.0",
    },
  };
});

describe("going back to an older release", () => {
  it("is refused past an applied step, naming the restore of the backup taken just before it", async () => {
    writeBackup("2026-11-20T08-00-00Z");
    writeBackup("2026-12-01T10-00-00Z");
    writeBackup("2026-12-02T08-00-00Z");

    const refusal = assertDataReadableBy(install, "v1.3.0");

    await expect(refusal).rejects.toThrow(
      "v1.3.0 can't read your data: it was upgraded for v1.4.0 (mongo-to-postgres, 2026-12-01).",
    );
    const { postgresFile, apiEnvFile } = backupFileSet(
      backups,
      "2026-12-01T10-00-00Z",
    );
    await expect(refusal).rejects.toThrow(
      new RegExp(
        `gaia restore --postgres \\S*${path.basename(postgresFile)} --env \\S*${path.basename(apiEnvFile)}\\nthen run this again`,
      ),
    );
  });

  it("says to stay on the newer release when no backup from before the step is left", async () => {
    writeBackup("2026-12-02T08-00-00Z");

    await expect(assertDataReadableBy(install, "v1.3.0")).rejects.toThrow(
      /no longer in .*backups, so stay on v1\.4\.0 or newer/,
    );
  });

  it("is allowed to the release the steps were applied for, and when none applied", async () => {
    await expect(assertDataReadableBy(install, "v1.4.0")).resolves.toBe(
      undefined,
    );
    rows.current = {};
    await expect(assertDataReadableBy(install, "v1.0.0")).resolves.toBe(
      undefined,
    );
  });
});
