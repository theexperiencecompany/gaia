import { beforeEach, describe, expect, it, vi } from "vitest";

const { dockerVolumeExists, runCommand } = vi.hoisted(() => ({
  dockerVolumeExists: vi.fn(),
  runCommand: vi.fn(),
}));
vi.mock("../../src/lib/child-process.js", () => ({ runCommand }));
vi.mock("../../src/lib/docker.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/docker.js")>()),
  dockerVolumeExists,
}));

import { UPGRADE_STEPS } from "../../src/upgrades/registry.js";
import {
  LEGACY_SANDBOX_VOLUME,
  legacySandboxWorkspace,
} from "../../src/upgrades/steps/legacy-sandbox-workspace.js";
import type { UpgradeInstall } from "../../src/upgrades/upgrades.types.js";

const install: UpgradeInstall = {
  repoPath: "/srv/gaia",
  dockerDir: "/srv/gaia/packages/cli/selfhost",
  composeArgs: ["-f", "docker-compose.selfhost.yml"],
  build: false,
  version: "v1.4.0",
};

beforeEach(() => {
  dockerVolumeExists.mockReset().mockResolvedValue(true);
  runCommand.mockReset().mockResolvedValue(undefined);
});

describe("moving the shared code-sandbox volume into per-user workspaces", () => {
  it("is registered after the move to PostgreSQL", () => {
    expect(UPGRADE_STEPS.map((step) => step.id)).toEqual([
      "mongo-to-postgres",
      "legacy-sandbox-workspace",
    ]);
  });

  it("is needed while the shared volume exists, and not once it is gone", async () => {
    await expect(legacySandboxWorkspace.needed(install)).resolves.toBe(true);
    expect(dockerVolumeExists).toHaveBeenCalledWith(LEGACY_SANDBOX_VOLUME);

    dockerVolumeExists.mockResolvedValue(false);
    await expect(legacySandboxWorkspace.needed(install)).resolves.toBe(false);
  });

  it("copies from the shared volume mounted read-only, in a one-off backend container", async () => {
    await legacySandboxWorkspace.run(install);

    const args = runCommand.mock.calls[0]?.[1] as string[];
    expect(args.slice(0, 3)).toEqual([
      "compose",
      "-f",
      "docker-compose.selfhost.yml",
    ]);
    expect(args).toEqual(
      expect.arrayContaining([
        "run",
        "--rm",
        "--no-deps",
        "gaia-sandbox-workspace:/legacy-sandbox-workspace:ro",
        "gaia-backend",
        "app.scripts.migrate_legacy_sandbox_workspace",
      ]),
    );
  });

  it("verifies by finding the copy's report, and fails when it is missing", async () => {
    runCommand.mockRejectedValue(new Error("Command failed with code 1:"));

    await expect(legacySandboxWorkspace.verify(install)).rejects.toThrow(
      "Command failed with code 1:",
    );
    const args = runCommand.mock.calls[0]?.[1] as string[];
    expect(args.join(" ")).toContain("report_path().is_file()");
    expect(args).not.toContain(
      "gaia-sandbox-workspace:/legacy-sandbox-workspace:ro",
    );
  });
});
