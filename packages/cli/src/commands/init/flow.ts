import * as os from "node:os";
import * as path from "node:path";
import { runCommand } from "../../lib/child-process.js";
import { writeConfig } from "../../lib/config.js";
import { DEFAULT_WEB_PORT, localApiUrl } from "../../lib/endpoints.js";
import type { SetupMode } from "../../lib/env-parser.js";
import { runEnvSetup, selectSetupMode } from "../../lib/env-setup.js";
import { portOverridesToDockerEnv } from "../../lib/env-writer.js";
import {
  createLogHandler,
  delay,
  dependencyStepProgress,
  runBasePrerequisiteChecks,
  runDeveloperPrerequisiteChecks,
  runPortChecks,
} from "../../lib/flow-utils.js";
import * as git from "../../lib/git.js";
import { findRepoRoot } from "../../lib/install-root.js";
import { waitForUpReadiness } from "../../lib/readiness.js";
import { startServices } from "../../lib/service-starter.js";
import { CLI_VERSION } from "../../lib/version.js";
import type { CLIStore } from "../../ui/store.js";
import { chooseRepoPath } from "./repo-path.js";

const DEV_MODE = process.env.GAIA_CLI_DEV === "true";

/** Get the repository on disk and return its path; null when it failed, with the error on the store. */
async function prepareRepository(
  store: CLIStore,
  setupMode: SetupMode,
  branch?: string,
): Promise<string | null> {
  if (DEV_MODE) {
    const repoPath = findRepoRoot() || "";
    if (!repoPath) {
      store.setError(
        new Error(
          "DEV_MODE: Could not find workspace root. Run from within the gaia repo.",
        ),
      );
      return null;
    }
    store.setStep("Repository Setup");
    store.setStatus("[DEV MODE] Using current workspace…");
    await delay(500);
    store.setStatus("Repository ready");
    return repoPath;
  }

  store.setStep("Repository Setup");
  const choice = await chooseRepoPath(
    store,
    setupMode === "selfhost"
      ? path.join(os.homedir(), "gaia")
      : path.resolve("gaia"),
  );
  if (choice === null) return null;
  const { repoPath, cloneFresh } = choice;
  if (!cloneFresh) {
    store.setStatus("Using the existing repository");
    return repoPath;
  }

  store.setStep("Repository Setup");
  store.setStatus("Preparing repository…");
  store.updateData("repoProgress", 0);
  store.updateData("repoPhase", "");

  try {
    await git.setupRepo(
      repoPath,
      "https://github.com/theexperiencecompany/gaia.git",
      (progress, phase) => {
        store.updateData("repoProgress", progress);
        if (phase) {
          store.updateData("repoPhase", phase);
          store.setStatus(`${phase}…`);
        } else {
          store.setStatus(`Cloning repository to ${repoPath}... ${progress}%`);
        }
      },
      branch,
    );
    store.setStatus("Repository ready");
  } catch (e) {
    store.setError(e as Error);
    return null;
  }
  return repoPath;
}

export async function runInitFlow(
  store: CLIStore,
  branch?: string,
): Promise<void> {
  // 0. Welcome
  store.setStep("Welcome");
  store.setStatus("Waiting for user input…");
  await store.waitForInput("welcome");

  const logHandler = createLogHandler(store);

  // 1. Prerequisites
  store.setStep("Prerequisites");
  store.setStatus("Checking system requirements…");

  if (!(await runBasePrerequisiteChecks(store))) {
    return;
  }

  // 2. Setup Mode
  const setupMode = await selectSetupMode(store);

  // Each mode publishes different host ports, so check after choosing.
  const ports = await runPortChecks(store, setupMode);
  if (ports === null) {
    return;
  }
  const portOverrides = ports.overrides;

  if (setupMode === "developer") {
    const developerPrereqs = await runDeveloperPrerequisiteChecks(store);
    if (!developerPrereqs) {
      return;
    }
  }

  const repoPath = await prepareRepository(store, setupMode, branch);
  if (repoPath === null) {
    return;
  }

  await delay(1000);

  // 3. Environment Setup (moved before tool install so we know the mode)
  await runEnvSetup(store, repoPath, setupMode, portOverrides);

  if (store.currentState.error) {
    return; // Abort if env setup failed
  }

  if (setupMode === "selfhost") {
    // Build and start services automatically on first init
    store.setStep("Project Setup");
    store.setStatus("Building and starting all services in Docker…");
    store.updateData(
      "dependencyPhase",
      "Building and starting Docker services…",
    );
    store.updateData("dependencyProgress", 0);
    store.updateData("dependencyLogs", []);
    store.updateData("dependencyComplete", false);

    const dockerLogHandler = dependencyStepProgress(store);

    // Try to pull pre-built images from GHCR first (fast path for self-hosters).
    // Fall back to building locally if pull fails (e.g. first release, no auth).
    let pullSucceeded = false;
    try {
      store.setStatus("Pulling pre-built images from registry…");
      await startServices(
        repoPath,
        "selfhost",
        (status) => store.setStatus(status),
        portOverrides,
        dockerLogHandler,
        { pull: "missing" },
      );
      pullSucceeded = true;
    } catch (e) {
      const reason = (e as Error).message?.split("\n")[0] ?? "unknown error";
      store.setStatus(
        `Registry pull failed (${reason}) — building images locally (this takes a few minutes)…`,
      );
    }

    if (!pullSucceeded) {
      try {
        await startServices(
          repoPath,
          "selfhost",
          (status) => store.setStatus(status),
          portOverrides,
          dockerLogHandler,
          { build: true },
        );
      } catch (e) {
        store.setError(
          new Error(`Failed to start services: ${(e as Error).message}`),
        );
        return;
      }
    }

    store.updateData("dependencyProgress", 100);
    store.updateData("dependencyComplete", true);

    const envMethod = store.currentState.data.envMethod ?? "manual";
    writeConfig({
      version: CLI_VERSION,
      setupComplete: true,
      setupMethod: envMethod,
      repoPath,
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
    });

    store.updateData("setupMode", setupMode);

    // Compose returning is not the stack answering — wait like `gaia up`;
    // on timeout the finish screen says so, exit stays 0.
    const readiness = await waitForUpReadiness(store, {
      apiUrl: localApiUrl("selfhost", portOverrides),
      webPort: portOverrides[DEFAULT_WEB_PORT] ?? DEFAULT_WEB_PORT,
    });
    store.updateData("stillStarting", !readiness.ready);

    store.setStep("Finished");
    store.setStatus(
      readiness.ready
        ? "Set up. GAIA is running."
        : "Containers are up but not answering yet — give it a minute, then open the setup link below.",
    );
    await store.waitForInput("exit");
    return;
  }

  // 4. Install Tools (developer mode only)
  store.setStep("Install Tools");
  store.setStatus("Installing toolchain…");
  store.updateData("dependencyPhase", "Initializing mise…");
  store.updateData("dependencyProgress", 0);
  store.updateData("dependencyLogs", []);

  try {
    store.updateData("dependencyPhase", "Trusting mise configuration…");
    await runCommand("mise", ["trust"], { cwd: repoPath, onLog: logHandler });
    store.updateData("dependencyProgress", 50);

    store.updateData(
      "dependencyPhase",
      "Installing tools (node, python, uv, nx)…",
    );
    await runCommand("mise", ["install"], {
      cwd: repoPath,
      onProgress: (progress) => {
        store.updateData("dependencyProgress", 50 + progress * 0.5);
      },
      onLog: logHandler,
    });

    store.updateData("dependencyProgress", 100);
    store.updateData("toolComplete", true);
  } catch (e) {
    store.setError(
      new Error(`Failed to install tools: ${(e as Error).message}`),
    );
    return;
  }

  await delay(1000);

  // 5. Project Setup (developer mode only)
  store.setStep("Project Setup");
  store.updateData("dependencyPhase", "Setting up project…");
  store.updateData("dependencyProgress", 0);
  store.updateData("dependencyComplete", false);
  store.updateData("repoPath", repoPath);
  store.updateData("dependencyLogs", []);

  try {
    store.updateData("dependencyProgress", 0);
    store.updateData(
      "dependencyPhase",
      "Running mise run bootstrap (all dependencies)…",
    );

    const dockerEnv =
      Object.keys(portOverrides).length > 0
        ? portOverridesToDockerEnv(portOverrides)
        : undefined;

    await runCommand("mise", ["run", "bootstrap"], {
      cwd: repoPath,
      onProgress: (progress) => {
        store.updateData("dependencyProgress", progress);
      },
      onLog: logHandler,
      env: dockerEnv,
    });

    store.updateData("dependencyProgress", 100);
    store.updateData("dependencyPhase", "Set up");
    store.updateData("dependencyComplete", true);
  } catch (e) {
    store.setError(
      new Error(`Failed to setup project: ${(e as Error).message}`),
    );
    return;
  }

  await delay(1000);

  const envMethod = store.currentState.data.envMethod ?? "manual";
  writeConfig({
    version: CLI_VERSION,
    setupComplete: true,
    setupMethod: envMethod,
    repoPath,
    createdAt: new Date().toISOString(),
    updatedAt: new Date().toISOString(),
  });

  store.setStep("Finished");
  store.setStatus("Set up. Run 'gaia dev' to start development mode.");
  await store.waitForInput("exit");
}
