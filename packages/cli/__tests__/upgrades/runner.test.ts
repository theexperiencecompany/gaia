import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppliedUpgrade } from "../../src/upgrades/record.js";

/** The install's upgrade_steps table, as the runner reads and writes it. */
const { database, runBackup, runCommand } = vi.hoisted(() => ({
  database: { rows: {} as Record<string, AppliedUpgrade>, reads: 0 },
  runBackup: vi.fn(),
  runCommand: vi.fn(),
}));
vi.mock("../../src/lib/child-process.js", () => ({ runCommand }));
vi.mock("../../src/commands/backup/flow.js", () => ({ runBackup }));
vi.mock("../../src/upgrades/record.js", () => ({
  readAppliedUpgrades: async () => {
    database.reads += 1;
    return { ...database.rows };
  },
  recordAppliedUpgrade: async (install: { version: string }, id: string) => {
    database.rows[id] = {
      appliedAt: new Date().toISOString(),
      release: install.version,
    };
  },
}));

import { runUpgradeSteps, WRITER_SERVICES } from "../../src/upgrades/runner.js";
import type {
  UpgradeInstall,
  UpgradeStep,
} from "../../src/upgrades/upgrades.types.js";

/** Everything the runner and its steps did, in order. */
let log: string[];
let install: UpgradeInstall;

/**
 * A step that exists only in this test: adding one is writing this object and
 * putting it in a list, nothing else.
 */
function testStep(
  id: string,
  options: {
    needed?: boolean;
    failIn?: "run" | "verify";
    runsBeforeSchema?: true;
  } = {},
): UpgradeStep {
  return {
    id,
    label: `Upgrading ${id}`,
    runsBeforeSchema: options.runsBeforeSchema,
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
      log.push(`${id}.recorded=${database.rows[id] ? 1 : 0}`);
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
  database.rows = {};
  database.reads = 0;
  const backupDir = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-backups-"));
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
      "docker run scripts.migrate_schema",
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
    expect(Object.keys(database.rows)).toEqual(["first", "second", "third"]);
    expect(database.rows.second?.release).toBe("v1.4.0");
  });

  it("runs a step that needs the older tables before this release changes them", async () => {
    const steps = [
      testStep("later"),
      testStep("old", { runsBeforeSchema: true }),
    ];

    const outcome = await runUpgradeSteps(install, quiet, steps);

    expect(outcome.applied).toEqual(["old", "later"]);
    expect(log.filter((line) => /run|backup/.test(line))).toEqual([
      "old.run",
      "docker run scripts.migrate_schema",
      "backup",
      "later.run",
    ]);
  });

  it("skips a step its database records as applied, and one that is not needed", async () => {
    database.rows = {
      done: { appliedAt: "2026-12-01T00:00:00.000Z", release: "v1.3.0" },
    };
    const steps = [
      testStep("done"),
      testStep("not-needed", { needed: false }),
      testStep("pending"),
    ];

    const outcome = await runUpgradeSteps(install, quiet, steps);

    expect(outcome.applied).toEqual(["pending"]);
    expect(log).not.toContain("done.run");
    expect(log).not.toContain("not-needed.run");
    expect(database.rows["not-needed"]).toBeUndefined();
  });

  it("never touches the database, nor stops GAIA, when no step is needed", async () => {
    const plans: number[] = [];

    const outcome = await runUpgradeSteps(
      install,
      { onPlan: (parts) => plans.push(parts.length), onPart: () => undefined },
      [testStep("not-needed", { needed: false })],
    );

    expect(outcome.applied).toEqual([]);
    expect(database.reads).toBe(0);
    expect(composeVerbs()).toEqual([]);
    expect(runBackup).not.toHaveBeenCalled();
    expect(plans).toEqual([0]);
  });

  it("only reads the record, and never stops GAIA, when every needed step already applied", async () => {
    database.rows = {
      done: { appliedAt: "2026-12-01T00:00:00.000Z", release: "v1.3.0" },
    };

    const outcome = await runUpgradeSteps(install, quiet, [testStep("done")]);

    expect(outcome.applied).toEqual([]);
    expect(database.reads).toBe(1);
    expect(composeVerbs()).toEqual([]);
    expect(runBackup).not.toHaveBeenCalled();
  });

  it("records a step only after its verify passes", async () => {
    const steps = [testStep("bad", { failIn: "verify" }), testStep("later")];

    await expect(runUpgradeSteps(install, quiet, steps)).rejects.toThrow(
      "Upgrading bad didn't finish: bad is wrong",
    );
    expect(database.rows.bad).toBeUndefined();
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
      "docker run scripts.migrate_schema",
    ]);
    expect(database.rows.ok).toBeTruthy();
    expect(database.rows.broken).toBeUndefined();
  });

  it("finishes the work on a rerun after a failure, without repeating the steps that applied", async () => {
    await expect(
      runUpgradeSteps(install, quiet, [
        testStep("ok"),
        testStep("flaky", { failIn: "run" }),
      ]),
    ).rejects.toThrow();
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
});
