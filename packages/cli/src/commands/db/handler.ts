/**
 * Handler for `gaia db migrate` — move the data a release before PostgreSQL
 * kept in MongoDB into PostgreSQL, then start GAIA again, as steps on the
 * shared run screen.
 * @module commands/db/handler
 */

import { setEnding } from "../../lib/command-ending.js";
import { runCommandUI } from "../../lib/command-runner.js";
import {
  DEFAULT_WEB_PORT,
  installWebUrl,
  localApiUrl,
} from "../../lib/endpoints.js";
import { readDockerComposePortOverrides } from "../../lib/env-writer.js";
import {
  advanceSubstep,
  endActiveStep,
  finishStep,
  initSteps,
  skipStep,
  startStep,
} from "../../lib/run-steps.js";
import { startServices } from "../../lib/service-starter.js";
import {
  composePhaseReporter,
  START_STEP,
  waitForGaia,
} from "../../lib/start-steps.js";
import type { CLIStore } from "../../ui/store.js";
import { LEGACY_MONGO_VOLUME, type MigratePart, runDbMigrate } from "./flow.js";

const MIGRATE_PARTS: readonly { id: MigratePart; label: string }[] = [
  { id: "stop", label: "Stopping the server" },
  { id: "source", label: "Opening the old data" },
  { id: "transfer", label: "Copying it into PostgreSQL" },
];

async function runDbMigrateFlow(store: CLIStore): Promise<void> {
  initSteps(store, [
    {
      id: "migrate",
      label: "Moving your data into PostgreSQL",
      doneLabel: "Moved your data into PostgreSQL",
    },
    START_STEP,
  ]);
  startStep(store, "migrate");
  let outcome: Awaited<ReturnType<typeof runDbMigrate>>;
  try {
    outcome = await runDbMigrate({
      onPart: (id) => advanceSubstep(store, "migrate", MIGRATE_PARTS, id),
    });
  } catch (e) {
    endActiveStep(store, "failed");
    store.setError(e as Error);
    return;
  }

  if (outcome.kind === "already-migrated") {
    finishStep(
      store,
      "migrate",
      `Your data was already moved into PostgreSQL on ${outcome.at.slice(0, 10)}`,
    );
    skipStep(store, "start");
    return;
  }
  if (outcome.kind === "nothing-to-migrate") {
    finishStep(
      store,
      "migrate",
      "Nothing to move: this install has no data from before PostgreSQL",
    );
    skipStep(store, "start");
    return;
  }

  finishStep(store, "migrate");
  const { repoPath } = outcome;
  const ports = readDockerComposePortOverrides(repoPath);
  let startedServices: number;
  try {
    ({ startedServices } = await startServices(
      repoPath,
      "selfhost",
      undefined,
      ports,
      composePhaseReporter(store),
    ));
  } catch (e) {
    endActiveStep(store, "failed");
    store.setError(e as Error);
    return;
  }
  const webPort = ports[DEFAULT_WEB_PORT] ?? DEFAULT_WEB_PORT;
  const readiness = await waitForGaia(
    store,
    { apiUrl: localApiUrl("selfhost", ports), webPort },
    startedServices,
  );
  if (!readiness.ready) {
    store.setError(
      new Error(
        "Your data is in PostgreSQL, but GAIA didn't answer in time after the restart.\n'gaia status' shows which part is down; 'gaia logs' shows why.",
      ),
    );
    return;
  }
  setEnding(store, {
    lead: "Open:",
    target: installWebUrl(repoPath, webPort),
    also: [
      `The old data stays in the Docker volume ${LEGACY_MONGO_VOLUME}; remove it with 'docker volume rm ${LEGACY_MONGO_VOLUME}' once you have checked GAIA.`,
    ],
  });
}

export async function runDbMigrateCommand(): Promise<void> {
  await runCommandUI({
    command: "run",
    whenNonInteractive: "plain",
    runFlow: runDbMigrateFlow,
    cancelHint:
      "The move stopped part way; run 'gaia db migrate' again to finish it.",
  });
}
