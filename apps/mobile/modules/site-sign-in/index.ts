import type { SiteLoginRequest } from "@gaia/shared/api/generated";
import { requireNativeModule } from "expo";

/** What the native sheet hands back: the site's stored values, localStorage still as its JSON. */
interface NativeLogin {
  url: string;
  cookies: SiteLoginRequest["cookies"];
  origin: string;
  localStorage: string;
}

const SiteSignIn = requireNativeModule<{
  signIn(url: string): Promise<NativeLogin | null>;
}>("SiteSignIn");

/**
 * Opens the real site on the phone for the user to sign in to; null when they close it.
 * Passwords stay between them and the site: only what the site stored comes back.
 */
export async function signInToSite(
  url: string,
): Promise<SiteLoginRequest | null> {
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
