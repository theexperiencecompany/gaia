/**
 * The link that opens the setup page and, on a server nobody has claimed yet,
 * proves whoever follows it runs that server.
 * @module lib/setup-link
 */

import * as fs from "node:fs";
import type { SetupStatusResponse } from "@gaia/shared/api/generated";
import { SETUP_TOKEN_PARAM } from "@gaia/shared/constants/setupLink";
import { parseEnvFileValues } from "./env-writer.js";
import { apiEnvPath } from "./install-root.js";

/**
 * The token the first account must present, or undefined once an owner exists.
 * A status that could not be read counts as no owner yet.
 */
export function pendingSetupToken(
  repoPath: string,
  status: SetupStatusResponse | null,
): string | undefined {
  if (status && !status.setup_token_required) return undefined;
  return parseEnvFileValues(fs.readFileSync(apiEnvPath(repoPath), "utf-8"))
    .SETUP_TOKEN;
}

/** The setup page's URL. The token sits in the fragment, which browsers never send to a server or its logs. */
export function setupPageUrl(webUrl: string, setupToken?: string): string {
  const page = `${webUrl}/setup`;
  return setupToken
    ? `${page}#${SETUP_TOKEN_PARAM}=${encodeURIComponent(setupToken)}`
    : page;
}
