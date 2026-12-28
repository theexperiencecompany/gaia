/** The CLI that runs the bridge daemon on a user's machine (`packages/cli`). */
export const BRIDGE_CLI_NAME = "gaia";

/**
 * Guided wizard: pairs the machine if it isn't paired yet, then connects a
 * local MCP server or folder. The single entry point users are pointed at.
 */
export const BRIDGE_ADD_COMMAND = "gaia bridge add";

/**
 * Device bridge setup docs. Mirrors DEVICE_BRIDGE_DOCS_URL in
 * `apps/api/app/constants/device_bridge.py`.
 */
export const DEVICE_BRIDGE_DOCS_URL =
  "https://docs.heygaia.io/cli/device-bridge";

/** How long the "device paired" screen stays up before returning to the list. */
export const DEVICE_APPROVED_REDIRECT_MS = 4000;

/** What people call the systems the CLI reports by their Node.js platform id. */
export const PLATFORM_NAMES: ReadonlyMap<string, string> = new Map([
  ["darwin", "macOS"],
  ["linux", "Linux"],
  ["win32", "Windows"],
]);
