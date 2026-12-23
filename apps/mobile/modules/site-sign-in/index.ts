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
  signIn(url: string): Promise<NativeLogin | null>;
}>("SiteSignIn");

/** Whether this app can open the sign-in sheet: iOS only, in builds that carry it. */
export const canSignInToSites = SiteSignIn !== null;

/**
 * Opens the real site on the phone for the user to sign in to; null when they close it.
 * Passwords stay between them and the site: only what the site stored comes back.
 */
export async function signInToSite(
  url: string,
): Promise<SiteLoginRequest | null> {
  if (!SiteSignIn) throw new Error("This app has no sign-in sheet");
  const login = await SiteSignIn.signIn(url);
  if (!login) return null;
  const stored = JSON.parse(login.localStorage) as [string, string][];
  return {
    url: login.url,
    cookies: login.cookies,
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
