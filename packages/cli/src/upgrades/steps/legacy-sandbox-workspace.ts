/**
 * Copy the code-sandbox volume every user shared before per-user isolation
 * into each user's own workspace. The old volume is mounted read-only and kept.
 * @module upgrades/steps/legacy-sandbox-workspace
 */

import { runCommand } from "../../lib/child-process.js";
import { dockerVolumeExists } from "../../lib/docker.js";
import type { UpgradeInstall, UpgradeStep } from "../upgrades.types.js";

export const LEGACY_SANDBOX_WORKSPACE = "legacy-sandbox-workspace";

/** The volume every code sandbox shared before per-user isolation. */
export const LEGACY_SANDBOX_VOLUME = "gaia-sandbox-workspace";
const LEGACY_SANDBOX_MOUNT = "/legacy-sandbox-workspace";

/** The service whose image, settings and workspace volume the copy runs with. */
const BACKEND_SERVICE = "gaia-backend";

/** Exits 0 only once the copy's report is in the workspace volume. */
const REPORT_WRITTEN =
  "import sys; from app.services.sandbox.legacy_workspace_migration import report_path; sys.exit(0 if report_path().is_file() else 1)";

function runInBackend(
  install: UpgradeInstall,
  args: readonly string[],
): Promise<void> {
  return runCommand(
    "docker",
    ["compose", ...install.composeArgs, "run", "--rm", "--no-deps", ...args],
    { cwd: install.dockerDir },
  );
}

export const legacySandboxWorkspace: UpgradeStep = {
  id: LEGACY_SANDBOX_WORKSPACE,
  label: "Moving shared code-sandbox files into per-user workspaces",
  needed: () => dockerVolumeExists(LEGACY_SANDBOX_VOLUME),
  // The script's report in the workspace volume makes a rerun a no-op.
  run: (install) =>
    runInBackend(install, [
      "-v",
      `${LEGACY_SANDBOX_VOLUME}:${LEGACY_SANDBOX_MOUNT}:ro`,
      BACKEND_SERVICE,
      "python",
      "-m",
      "app.scripts.migrate_legacy_sandbox_workspace",
      "--legacy-root",
      LEGACY_SANDBOX_MOUNT,
    ]),
  verify: (install) =>
    runInBackend(install, [BACKEND_SERVICE, "python", "-c", REPORT_WRITTEN]),
};
