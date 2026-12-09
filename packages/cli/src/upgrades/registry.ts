/**
 * Every data upgrade step, in the order they apply. A new step is one file in
 * steps/ and one line appended here; never reorder or remove an entry.
 * @module upgrades/registry
 */

import { legacySandboxWorkspace } from "./steps/legacy-sandbox-workspace.js";
import { mongoToPostgres } from "./steps/mongo-to-postgres.js";
import type { UpgradeStep } from "./upgrades.types.js";

export const UPGRADE_STEPS: readonly UpgradeStep[] = [
  mongoToPostgres,
  legacySandboxWorkspace,
];
