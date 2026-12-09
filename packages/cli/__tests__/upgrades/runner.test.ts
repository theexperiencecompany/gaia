import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GaiaConfig } from "../../src/lib/config.js";

const { config, runBackup, runCommand } = vi.hoisted(() => ({
  config: { current: null as Partial<GaiaConfig> | null },
  runBackup: vi.fn(),
  runCommand: vi.fn(),
}));
vi.mock("../../src/lib/child-process.js", () => ({ runCommand }));
vi.mock("../../src/commands/backup/flow.js", () => ({ runBackup }));
vi.mock("../../src/lib/config.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/config.js")>()),
  readConfig: () => config.current,
  updateConfig: (partial: Partial<GaiaConfig>) => {
    config.current = { ...config.current, ...partial };
  },
}));

import { UPGRADE_STEPS } from "../../src/upgrades/registry.js";
import { runUpgradeSteps, WRITER_SERVICES } from "../../src/upgrades/runner.js";
import { MONGO_TO_POSTGRES } from "../../src/upgrades/steps/mongo-to-postgres.js";
import type {
  UpgradeInstall,
  UpgradeStep,
} from "../../src/upgrades/upgrades.types.js";

/** Everything the runner and its steps did, in order. */
let log: string[];
let install: UpgradeInstall;
let backupDir: string;

/**
 * A step that exists only in this test: adding one is writing this object and
 * putting it in a list, nothing else.
 */
function testStep(
  id: string,
  options: { needed?: boolean; failIn?: "run" | "verify" } = {},
): UpgradeStep {
  return {
    id,
    label: `Upgrading ${id}`,
    needed: async () => {
      log.push(`${id}.needed`);
      return options.needed ?? true;
    },
    run: async () => {
      log.push(`${id}.run`);
      if (options.failIn === "run") throw new Error(`${id} broke`);
    },
    verify: async () => {
      log.push(`${id}.verify`);
      // The record must not exist yet while verify runs.
      log.push(`${id}.recorded=${config.current?.upgradeSteps?.[id] ? 1 : 0}`);
      if (options.failIn === "verify") throw new Error(`${id} is wrong`);
    },
  };
}

const quiet = { onPlan: () => undefined, onPart: () => undefined };

function composeVerbs(): string[] {
  return log.filter((line) => line.startsWith("docker "));
}

beforeEach(() => {
  log = [];
  config.current = null;
  backupDir = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-backups-"));
  install = {
    repoPath: "/srv/gaia",
    dockerDir: "/srv/gaia/packages/cli/selfhost",
    composeArgs: ["-f", "docker-compose.selfhost.yml"],
    build: false,
    version: "v1.4.0",
  };
  runCommand.mockReset().mockImplementation(async (_cmd, args: string[]) => {
    const verb = args.find((a) => a === "stop" || a === "run");
    log.push(`docker ${verb} ${args.at(-1)}`);
  });
  runBackup.mockReset().mockImplementation(async () => {
    log.push("backup");
    return { postgresFile: path.join(backupDir, "postgres-x.sql") };
  });
});

describe("the data upgrade runner", () => {
  it("runs the pending steps in registry order, after stopping the writers, readying the schema and backing up", async () => {
    const steps = [testStep("first"), testStep("second"), testStep("third")];

    const outcome = await runUpgradeSteps(install, quiet, steps);

    expect(outcome.applied).toEqual(["first", "second", "third"]);
    expect(log).toEqual([
      "first.needed",
      "second.needed",
      "third.needed",
      `docker stop ${WRITER_SERVICES.at(-1)}`,
      "docker run migrate",
      "backup",
      "first.run",
      "first.verify",
      "first.recorded=0",
      "second.run",
      "second.verify",
      "second.recorded=0",
      "third.run",
      "third.verify",
      "third.recorded=0",
    ]);
    expect(Object.keys(config.current?.upgradeSteps ?? {})).toEqual([
      "first",
      "second",
      "third",
    ]);
    expect(config.current?.upgradeSteps?.second).toMatchObject({
      release: "v1.4.0",
      backupDir,
    });
  });

  it("skips a step already recorded as applied without probing it, and one that is not needed", async () => {
    config.current = {
      upgradeSteps: { done: { appliedAt: "2026-12-01T00:00:00.000Z" } },
    };
    const steps = [
      testStep("done"),
      testStep("not-needed", { needed: false }),
      testStep("pending"),
    ];

    const outcome = await runUpgradeSteps(install, quiet, steps);

    expect(outcome.applied).toEqual(["pending"]);
    expect(log).not.toContain("done.needed");
    expect(log).not.toContain("done.run");
    expect(log).not.toContain("not-needed.run");
    expect(config.current?.upgradeSteps?.["not-needed"]).toBeUndefined();
  });

  it("touches nothing, and never stops GAIA, when no step is pending", async () => {
    const plans: number[] = [];

    const outcome = await runUpgradeSteps(
      install,
      { onPlan: (parts) => plans.push(parts.length), onPart: () => undefined },
      [testStep("not-needed", { needed: false })],
    );

    expect(outcome.applied).toEqual([]);
    expect(composeVerbs()).toEqual([]);
    expect(runBackup).not.toHaveBeenCalled();
    expect(plans).toEqual([0]);
  });

  it("records a step only after its verify passes", async () => {
    const steps = [testStep("bad", { failIn: "verify" }), testStep("later")];

    await expect(runUpgradeSteps(install, quiet, steps)).rejects.toThrow(
      "Upgrading bad didn't finish: bad is wrong",
    );
    expect(config.current?.upgradeSteps?.bad).toBeUndefined();
  });

  it("halts at a failed step, runs none after it, leaves the writers stopped and names the fix", async () => {
    const steps = [
      testStep("ok"),
      testStep("broken", { failIn: "run" }),
      testStep("after"),
    ];

    const failure = runUpgradeSteps(install, quiet, steps);

    await expect(failure).rejects.toThrow(
      /^Upgrading broken didn't finish: broken broke\nGAIA's server stays stopped .*\nFix the cause above, then run 'gaia up' to try again\.$/s,
    );
    expect(log).not.toContain("after.run");
    // Nothing started the writers again after stopping them.
    expect(composeVerbs()).toEqual([
      `docker stop ${WRITER_SERVICES.at(-1)}`,
      "docker run migrate",
    ]);
    expect(config.current?.upgradeSteps?.ok).toBeTruthy();
    expect(config.current?.upgradeSteps?.broken).toBeUndefined();
  });

  it("finishes the work on a rerun after a failure, without repeating the steps that applied", async () => {
    const flaky = testStep("flaky", { failIn: "run" });
    const steps = [testStep("ok"), flaky];
    await expect(runUpgradeSteps(install, quiet, steps)).rejects.toThrow();
    log = [];

    const outcome = await runUpgradeSteps(install, quiet, [
      testStep("ok"),
      testStep("flaky"),
    ]);

    expect(outcome.applied).toEqual(["flaky"]);
    expect(log).not.toContain("ok.run");
    expect(log).toContain("flaky.run");
    // A third run finds nothing to do.
    log = [];
    await expect(
      runUpgradeSteps(install, quiet, [testStep("ok"), testStep("flaky")]),
    ).resolves.toEqual({ applied: [] });
    expect(composeVerbs()).toEqual([]);
  });

  it("keeps the writers stopped and says so when the backup before the steps fails", async () => {
    runBackup.mockRejectedValue(
      new Error("PostgreSQL wasn't backed up: disk full"),
    );

    await expect(
      runUpgradeSteps(install, quiet, [testStep("pending")]),
    ).rejects.toThrow(
      /^Your data wasn't upgraded: PostgreSQL wasn't backed up: disk full\nGAIA's server stays stopped/,
    );
    expect(log).not.toContain("pending.run");
  });

  it("honours the move to PostgreSQL that `gaia db migrate` recorded before upgrade steps existed", async () => {
    config.current = { legacyDataMigratedAt: "2026-12-01T10:00:00.000Z" };
    const mongo = UPGRADE_STEPS.find((step) => step.id === MONGO_TO_POSTGRES);
    if (!mongo) throw new Error("the registry has no MongoDB step");
    const needed = vi.spyOn(mongo, "needed");

    const outcome = await runUpgradeSteps(install, quiet, [mongo]);

    expect(outcome.applied).toEqual([]);
    expect(needed).not.toHaveBeenCalled();
    expect(config.current?.upgradeSteps?.[MONGO_TO_POSTGRES]).toEqual({
      appliedAt: "2026-12-01T10:00:00.000Z",
    });
    expect(config.current?.legacyDataMigratedAt).toBeUndefined();
  });
});
