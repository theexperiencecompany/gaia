import { execFileSync } from "node:child_process";
import { mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const BUNDLE_ID = "io.heygaia.gaiamobile";
const CATALOGUE = fileURLToPath(new URL("./Gaia.storekit", import.meta.url));
/** Where the simulator's store keeps what was bought; Apple documents none of it. */
const STORE_TABLES = /^(octane|transaction|subscription_status)/;

interface TestStoreOptions {
  /** A purchase waits for someone else's approval. */
  needsApproval?: boolean;
}

/** The simulator the suite runs on: the one named by its id, else the only one booted. */
function simulatorId(): string {
  const named = process.env.MOBILE_SIM_DEVICE ?? "";
  if (/^[0-9a-f-]{36}$/i.test(named)) return named;
  const { devices } = JSON.parse(
    execFileSync("xcrun", ["simctl", "list", "devices", "booted", "-j"], {
      encoding: "utf8",
    }),
  ) as { devices: Record<string, { udid: string }[]> };
  const [only, ...others] = Object.values(devices).flat();
  if (!only || others.length > 0)
    throw new Error(
      "set MOBILE_SIM_DEVICE to the id of the simulator to sell on: its store is emptied",
    );
  return only.udid;
}

const sqlite = (file: string, sql: string): string => {
  try {
    return execFileSync("sqlite3", [file, sql], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    });
  } catch {
    return ""; // Not a database this user can read, so not the store's.
  }
};

/**
 * Fill the simulator's own App Store with GAIA's two plans and nothing bought.
 *
 * Xcode does this from a scheme; a prebuilt app has none, so the file goes where Xcode puts
 * it. Apple's purchase sheet is outside the app and cannot be tapped, so the store answers it.
 */
export function openTestStore({
  needsApproval = false,
}: TestStoreOptions = {}): void {
  const device = simulatorId();
  const simctl = (...args: string[]) => {
    try {
      execFileSync("xcrun", ["simctl", ...args], { stdio: "ignore" });
    } catch {
      // The app or the store's process was not running.
    }
  };
  const data = join(
    homedir(),
    "Library/Developer/CoreSimulator/Devices",
    device,
    "data",
  );
  const files = readdirSync(data, { recursive: true, encoding: "utf8" });
  const folder = files.find((file) => file.endsWith("/Octane"));
  if (!folder)
    throw new Error("this simulator has no store yet: open the app once first");

  simctl("terminate", device, BUNDLE_ID);
  simctl("spawn", device, "killall", "-9", "storekitd");
  for (const file of files.filter((name) => /\.(db|sqlite\d*)$/.test(name))) {
    const path = join(data, file);
    const tables = sqlite(
      path,
      "select name from sqlite_master where type='table'",
    )
      .split("\n")
      .filter((table) => STORE_TABLES.test(table));
    for (const table of tables) sqlite(path, `delete from "${table}"`);
  }

  const catalogue = JSON.parse(readFileSync(CATALOGUE, "utf8")) as {
    settings: Record<string, unknown>;
  };
  catalogue.settings = {
    ...catalogue.settings,
    _disableDialogs: true,
    _askToBuyEnabled: needsApproval,
  };
  const shelf = join(data, folder, BUNDLE_ID);
  mkdirSync(shelf, { recursive: true });
  writeFileSync(
    join(shelf, "Configuration.storekit"),
    JSON.stringify(catalogue),
  );
  simctl("spawn", device, "killall", "-9", "storekitd");
}
