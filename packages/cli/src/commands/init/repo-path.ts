import * as fs from "node:fs";
import * as path from "node:path";
import { delay } from "../../lib/flow-utils.js";
import { isGaiaCheckout } from "../../lib/install-root.js";
import type { CLIStore } from "../../ui/store.js";

const PATH_ERROR_MS = 2000;

/** Where the wizard installs, and whether that folder still needs a clone. */
export interface RepoChoice {
  repoPath: string;
  cloneFresh: boolean;
}

/** Ask for a folder until one is usable; null when the user cancelled or it could not be cleared. */
export async function chooseRepoPath(
  store: CLIStore,
  defaultPath: string,
): Promise<RepoChoice | null> {
  while (true) {
    const answer: string = await store.waitForInput("repo_path", {
      default: defaultPath,
    });
    const repoPath = path.resolve(answer);

    const problem = unusableReason(repoPath);
    if (problem !== null) {
      store.setError(new Error(problem));
      await delay(PATH_ERROR_MS);
      store.setError(null);
      continue;
    }
    if (!isGaiaCheckout(repoPath)) return { repoPath, cloneFresh: true };

    store.updateData("existingRepoPath", repoPath);
    const action = await store.waitForInput("existing_repo");
    if (action === "different_path") continue;
    if (action === "use_existing") return { repoPath, cloneFresh: false };
    if (action === "delete_reclone") {
      return removeCheckout(store, repoPath)
        ? { repoPath, cloneFresh: true }
        : null;
    }
    store.setError(new Error("Setup cancelled by user."));
    return null;
  }
}

/** Why repoPath cannot hold an install; null for a free path, an empty folder or a GAIA checkout. */
function unusableReason(repoPath: string): string | null {
  if (!fs.existsSync(repoPath)) return null;
  if (!fs.statSync(repoPath).isDirectory()) {
    return `Path ${repoPath} exists and is not a directory.`;
  }
  if (isGaiaCheckout(repoPath) || fs.readdirSync(repoPath).length === 0) {
    return null;
  }
  return `Directory ${repoPath} is not empty and is not a GAIA installation. Please choose another path.`;
}

/** Delete the checkout at repoPath; false when it could not be, with the error on the store. */
function removeCheckout(store: CLIStore, repoPath: string): boolean {
  store.setStatus("Removing existing installation…");
  try {
    fs.rmSync(repoPath, { recursive: true, force: true });
    return true;
  } catch (e) {
    store.setError(
      new Error(
        `Failed to remove directory: ${(e as Error).message}\nTry removing it manually: rm -rf "${repoPath}"`,
      ),
    );
    return false;
  }
}
