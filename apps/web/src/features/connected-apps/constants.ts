import type { ConnectedAppAccess } from "@shared/api/generated";

/** Where the authorization server sends a person to approve an app; it names the request in CONSENT_REQUEST_PARAM. */
export const CONSENT_PATH = "/connected-apps/consent";

export const CONSENT_REQUEST_PARAM = "request";

export const ACCESS_LABELS: Record<ConnectedAppAccess, string> = {
  read: "Read only",
  read_write: "Read and change",
};
