import {
  CONNECT_RUNNERS,
  type ConnectRunner,
  GAIA_CONNECT_DEFAULT_API_ORIGIN,
  GAIA_CONNECT_INSTALL_URL,
} from "./constants";

/** The origin the local `gaia-connect` tool must talk to: the web's API base
 * without its `/api/v1` path, since the tool appends that itself. A same-origin
 * base (self-host) resolves against the page the user is on. */
export function connectApiOrigin(apiBaseUrl: string, pageUrl: string): string {
  return new URL(apiBaseUrl, pageUrl).origin;
}

/** The `--api` override the command needs, or null when the web's API is the
 * tool's built-in default (production), so the pasted command stays short. */
export function connectApiOverride(
  apiBaseUrl: string,
  pageUrl: string,
): string | null {
  const origin = connectApiOrigin(apiBaseUrl, pageUrl);
  return origin === GAIA_CONNECT_DEFAULT_API_ORIGIN ? null : origin;
}

const LOCAL_HOSTNAMES = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** A localhost API means a developer's own checkout: the published CLI may not
 * carry `connect` yet, and they want the source in this repo anyway. */
export function isLocalApiOrigin(apiOrigin: string): boolean {
  return LOCAL_HOSTNAMES.has(new URL(apiOrigin).hostname);
}

/** The runners worth offering for this API: `source` only when it's a
 * developer's localhost checkout, where the source is right there. */
export function connectRunnersFor(
  apiOrigin: string | null,
): readonly ConnectRunner[] {
  const local = apiOrigin !== null && isLocalApiOrigin(apiOrigin);
  return CONNECT_RUNNERS.filter((r) => r !== "source" || local);
}

export interface ConnectCommandOptions {
  token: string;
  /** From `connectApiOverride`; null means the tool's default API. */
  apiOrigin: string | null;
  runner: ConnectRunner;
}

/** The one command a user pastes to sync their browser's logins. The tool
 * detects the browser and asks which sites to sync itself; every runner
 * hands it the same flags. */
export function buildConnectCommand({
  token,
  apiOrigin,
  runner,
}: ConnectCommandOptions): string {
  const flags = ["--token", token];
  if (apiOrigin) flags.push("--api", apiOrigin);
  switch (runner) {
    case "curl":
      return `curl -fsSL ${GAIA_CONNECT_INSTALL_URL} | sh -s -- ${flags.join(" ")}`;
    case "npx":
      return `npx @heygaia/cli connect ${flags.join(" ")}`;
    case "pnpm":
      return `pnpm dlx @heygaia/cli connect ${flags.join(" ")}`;
    case "bun":
      return `bunx @heygaia/cli connect ${flags.join(" ")}`;
    case "source":
      if (apiOrigin === null) {
        throw new Error("The from-source runner needs an explicit API origin");
      }
      return `go run -C tools/gaia-connect . ${flags.join(" ")}`;
  }
}

/** "9:58" from seconds remaining, clamped at 0:00 once expired. */
export function formatCountdown(secondsLeft: number): string {
  const total = Math.max(0, Math.floor(secondsLeft));
  const minutes = Math.floor(total / 60);
  const seconds = String(total % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}
