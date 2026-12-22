/** Where a phone gets the app: the App Store or TestFlight page. Unset until there is one. */
export const MOBILE_INSTALL_URL =
  process.env.NEXT_PUBLIC_MOBILE_INSTALL_URL?.trim() || null;

/** How often an open pairing screen asks whether a phone has linked. */
export const LINK_POLL_MS = 2_000;
