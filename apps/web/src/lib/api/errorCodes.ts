import { INSTRUCTIONS_CONFLICT_CODE } from "@shared/constants/instructions";
import { ACCOUNT_BEING_DELETED } from "@shared/settings/accountDeletion";

// API error codes shared with the backend (apps/api/app/constants/error_codes.py).
export const API_ERROR_CODES = {
  NOT_AUTHENTICATED: "NOT_AUTHENTICATED",
  INTEGRATION_NOT_CONNECTED: "INTEGRATION_NOT_CONNECTED",
  INVALID_CREDENTIALS: "invalid_credentials",
  REGISTRATION_CLOSED: "registration_closed",
  INVITE_INVALID: "invite_invalid",
  SETUP_TOKEN_INVALID: "setup_token_invalid",
  CANNOT_REMOVE_ADMIN: "cannot_remove_admin",
  INSTRUCTIONS_CONFLICT: INSTRUCTIONS_CONFLICT_CODE,
  MAINTENANCE: "MAINTENANCE",
  ACCOUNT_BEING_DELETED,
} as const;

export const HTTP_BAD_REQUEST = 400;
export const HTTP_UNAUTHORIZED = 401;
export const HTTP_PAYMENT_REQUIRED = 402;
const HTTP_SERVICE_UNAVAILABLE = 503;

/** The API is switched off for an upgrade; any other 503 is an ordinary failure. */
export const isMaintenanceResponse = (
  status: number,
  code: string | null | undefined,
): boolean =>
  status === HTTP_SERVICE_UNAVAILABLE && code === API_ERROR_CODES.MAINTENANCE;
