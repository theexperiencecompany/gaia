import { SETUP_TOKEN_PARAM } from "@shared/constants/setupLink";

let linkToken: string | null = null;

/**
 * Keep the setup token this page's link carried and drop it from the address
 * bar, so analytics, a copied URL and the browser history never hold it.
 */
export function takeSetupLinkToken(): void {
  const { hash, pathname, search } = window.location;
  const token = new URLSearchParams(hash.slice(1)).get(SETUP_TOKEN_PARAM);
  if (!token) return;
  linkToken = token;
  window.history.replaceState(window.history.state, "", `${pathname}${search}`);
}

/** The setup token the link carried, or null when it had none. */
export const getSetupLinkToken = (): string | null => linkToken;
