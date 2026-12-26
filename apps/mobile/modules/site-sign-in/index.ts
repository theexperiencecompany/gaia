import type { SiteLoginRequest } from "@gaia/shared/api/generated";
import { requireOptionalNativeModule } from "expo";

/** What the native sheet hands back: the site's stored values, localStorage still as its JSON. */
interface NativeLogin {
  url: string;
  cookies: SiteLoginRequest["cookies"];
  origin: string;
  localStorage: string;
}

// Null on an app built before the sheet existed, which can still get this code as an update.
const SiteSignIn = requireOptionalNativeModule<{
  signIn(url: string, sites: readonly string[]): Promise<NativeLogin | null>;
}>("SiteSignIn");

/** Whether this app can open the sign-in sheet: iOS only, in builds that carry it. */
export const canSignInToSites = SiteSignIn !== null;

/** Whether a cookie's domain is one of the sites, or under one. */
const isOnSites = (domain: string, sites: readonly string[]) => {
  const host = domain.replace(/^\./, "").toLowerCase();
  return sites.some((site) => host === site || host.endsWith(`.${site}`));
};

/**
 * Opens the real site on the phone for the user to sign in to, until they are in or say so; null when they close it.
 * Passwords stay between them and the site: only what `sites` stored comes back, so a
 * login to the Google or Apple account used on the way never leaves the phone.
 */
export async function signInToSite(
  url: string,
  sites: readonly string[],
): Promise<SiteLoginRequest | null> {
  if (!SiteSignIn) throw new Error("This app has no sign-in sheet");
  const login = await SiteSignIn.signIn(url, sites);
  if (!login) return null;
  const stored = JSON.parse(login.localStorage) as [string, string][];
  return {
    url: login.url,
    cookies: login.cookies.filter(({ domain }) => isOnSites(domain, sites)),
    origins: stored.length
      ? [
          {
            origin: login.origin,
            localStorage: stored.map(([name, value]) => ({ name, value })),
          },
        ]
      : [],
  };
}
