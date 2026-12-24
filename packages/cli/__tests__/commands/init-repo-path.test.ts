import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { chooseRepoPath } from "../../src/commands/init/repo-path.js";
import { isGaiaCheckout } from "../../src/lib/install-root.js";
import type { CLIStore } from "../../src/ui/store.js";

vi.mock("../../src/lib/flow-utils.js", () => ({
  delay: () => Promise.resolve(),
}));
vi.mock("../../src/lib/install-root.js", () => ({
  isGaiaCheckout: (dir: string) => fs.existsSync(path.join(dir, "gaia-marker")),
}));

let root: string;
beforeEach(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-init-"));
});
afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

/** Answer the wizard's questions in order, and collect the errors it showed. */
function answering(...answers: string[]) {
  const errors: string[] = [];
  const store = {
    waitForInput: async () => answers.shift(),
    setError: (error: Error | null) => {
      if (error) errors.push(error.message);
    },
    setStatus: vi.fn(),
    updateData: vi.fn(),
  } as unknown as CLIStore;
  return { store, errors };
}

function checkout(name: string): string {
  const dir = path.join(root, name);
  fs.mkdirSync(dir);
  fs.writeFileSync(path.join(dir, "gaia-marker"), "");
  return dir;
}

describe("choosing the folder gaia init installs into", () => {
  it("asks again after a file and a folder with other things in it", async () => {
    const file = path.join(root, "file");
    fs.writeFileSync(file, "");
    const busy = path.join(root, "busy");
    fs.mkdirSync(path.join(busy, "photos"), { recursive: true });
    const free = path.join(root, "free");
    const { store, errors } = answering(file, busy, free);

    expect(await chooseRepoPath(store, free)).toEqual({
      repoPath: free,
      cloneFresh: true,
    });
    expect(errors).toEqual([
      expect.stringContaining("is not a directory"),
      expect.stringContaining("is not empty"),
    ]);
    expect(fs.existsSync(path.join(busy, "photos"))).toBe(true);
  });

  it("keeps the existing checkout when told to use it", async () => {
    const dir = checkout("gaia");
    const { store } = answering(dir, "use_existing");
    expect(await chooseRepoPath(store, dir)).toEqual({
      repoPath: dir,
      cloneFresh: false,
    });
    expect(isGaiaCheckout(dir)).toBe(true);
  });

  it("deletes the existing checkout only when told to", async () => {
    const kept = checkout("kept");
    const dropped = checkout("dropped");
    const { store } = answering(
      kept,
      "different_path",
      dropped,
      "delete_reclone",
    );
    expect(await chooseRepoPath(store, kept)).toEqual({
      repoPath: dropped,
      cloneFresh: true,
    });
    expect([fs.existsSync(kept), fs.existsSync(dropped)]).toEqual([
      true,
      false,
    ]);
  });

  it("stops when the user leaves the question", async () => {
    const dir = checkout("gaia");
    const { store, errors } = answering(dir, "exit");
    expect(await chooseRepoPath(store, dir)).toBeNull();
    expect(errors).toEqual(["Setup cancelled by user."]);
    expect(fs.existsSync(dir)).toBe(true);
  });
});
