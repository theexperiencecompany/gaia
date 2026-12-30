/** The marketplace inside the app; /marketplace is the public one. */
export const MY_INTEGRATIONS_PATH = "/integrations";

export const APP_MARKETPLACE_PATH = "/integrations/marketplace";

/**
 * Why a bot connect link bounced to /integrations (`?connect_error=`), keyed by
 * the reasons `_connect_link_error` in the API's integrations config routes sends.
 */
export const CONNECT_LINK_ERROR_MESSAGES = {
  invalid_or_expired_link:
    "That connect link has expired or was already used. Ask GAIA for a new one.",
  could_not_start:
    "Couldn't start that connection. Ask GAIA for a new link and try again.",
  not_confirmed:
    "Nothing was connected. Open the link again and press Continue there.",
} as const;

/**
 * Carries a bot connect link's code from /connect/<code> to the /connect page,
 * so the live code never sits in a page URL that analytics and replay record.
 * Lives as long as the code itself (CONNECT_LINK_TTL_MINUTES in the API).
 */
export const CONNECT_LINK_COOKIE = "gaia_connect_code";
export const CONNECT_LINK_COOKIE_MAX_AGE_SECONDS = 60 * 60;
export const CONNECT_LINK_PATH = "/connect";

/**
 * What a finished sign-in did to the user's accounts, sent by the API's Composio
 * callback as `?account_outcome=` (AccountConnectOutcome in the API).
 */
export const ACCOUNT_OUTCOME_PARAM = "account_outcome";
export const AccountOutcome = {
  RECONNECTED: "reconnected",
  ALREADY_CONNECTED: "already_connected",
} as const;

/** How often a live CLI sign-in is re-read while the user approves it. */
export const CLI_LOGIN_POLL_MS = 1500;

/** The API's refusal of one more app of the user's own; its fix says how to make room. */
export const APP_LIMIT_ERROR_CODE = "composio_toolkit_limit_reached";

/** How long the search rests before the server is asked for it. */
export const APP_SEARCH_DEBOUNCE_MS = 300;

/** Said when the desktop app has opened an app's sign-in in the browser. */
export const finishInBrowserMessage = (name: string) =>
  `Finish connecting ${name} in your browser.`;

/** The integrations page with one integration's sidebar open; refresh refetches a list that may not hold it yet. */
export const integrationPagePath = (
  integrationId: string,
  { refresh = false }: { refresh?: boolean } = {},
) =>
  `${MY_INTEGRATIONS_PATH}?id=${encodeURIComponent(integrationId)}${refresh ? "&refresh=true" : ""}`;
