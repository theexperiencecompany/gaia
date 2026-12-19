import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import { ApiError } from "@/lib/api";
import {
  AUTH_REDIRECT_URI,
  CLOUD_API_ORIGIN,
  normalizeOrigin,
} from "@/lib/constants";
import { getDeviceInfo } from "@/lib/device-info";
import { queryClient } from "@/lib/query-client";
import { type Session, type UserProfile, useSessionStore } from "@/lib/session";
import {
  deleteStoredSession,
  readStoredSession,
  writeStoredSession,
} from "@/lib/session-storage";
import {
  claimQrCode,
  fetchMe,
  getGoogleLoginUrl,
  logoutSession,
  toProfile,
} from "./auth-api";

WebBrowser.maybeCompleteAuthSession();

async function persist(session: Session): Promise<Session> {
  await writeStoredSession(session);
  useSessionStore.getState().setSession(session);
  return session;
}

/** Load the saved session at launch, then refresh the profile in the background. */
export async function restoreSession(): Promise<void> {
  const stored = await readStoredSession();
  if (!stored) {
    useSessionStore.getState().setSignedOut();
    return;
  }
  useSessionStore.getState().setSession(stored);
  try {
    const user = await fetchMe(stored.origin, {
      token: stored.token,
      devUser: stored.devUser,
    });
    await persist({ ...stored, user: { ...stored.user, ...user } });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      await deleteStoredSession();
      useSessionStore.getState().setSignedOut();
    }
  }
}

/** Exchange a WorkOS mobile-login token (Google flow) for a persisted session. */
export async function signInWithToken(
  token: string,
  origin: string = CLOUD_API_ORIGIN,
): Promise<Session> {
  const cleanOrigin = normalizeOrigin(origin);
  const user = await fetchMe(cleanOrigin, { token, devUser: null });
  return persist({ origin: cleanOrigin, token, devUser: null, user });
}

const inflightQrClaims = new Map<string, Promise<Session>>();

/**
 * Claim a one-time QR code from web chat against the origin the QR named.
 * De-duplicated per code so a remounted screen never consumes the single-use
 * code twice.
 */
export function completeQrLogin(
  origin: string,
  code: string,
): Promise<Session> {
  const key = `${normalizeOrigin(origin)}:${code}`;
  const existing = inflightQrClaims.get(key);
  if (existing) return existing;
  const claim = claimQrLogin(origin, code).finally(() => {
    inflightQrClaims.delete(key);
  });
  inflightQrClaims.set(key, claim);
  return claim;
}

async function claimQrLogin(origin: string, code: string): Promise<Session> {
  const cleanOrigin = normalizeOrigin(origin);
  const device = await getDeviceInfo();
  const claim = await claimQrCode(cleanOrigin, code, device);
  const token = claim.token ?? null;
  const devUser = claim.dev_user ?? null;
  let user: UserProfile;
  if (claim.user?.email) {
    user = toProfile(claim.user);
  } else {
    user = await fetchMe(cleanOrigin, { token, devUser });
  }
  return persist({ origin: cleanOrigin, token, devUser, user });
}

/** Start the Google sign-in browser session. Returns null when the user dismisses it. */
export async function signInWithGoogle(): Promise<Session | null> {
  const origin = CLOUD_API_ORIGIN;
  const authUrl = await getGoogleLoginUrl(origin);
  const result = await WebBrowser.openAuthSessionAsync(
    authUrl,
    AUTH_REDIRECT_URI,
  );
  if (result.type !== "success" || !result.url) return null;
  const parsed = Linking.parse(result.url);
  const error = parsed.queryParams?.error;
  if (typeof error === "string" && error.length > 0) {
    throw new Error(`Google sign-in failed: ${error}`);
  }
  const token = parsed.queryParams?.token;
  if (typeof token !== "string" || token.length === 0) {
    throw new Error("Google sign-in did not return a session.");
  }
  return signInWithToken(token, origin);
}

export async function signOut(): Promise<void> {
  const session = useSessionStore.getState().session;
  if (session) await logoutSession(session);
  await deleteStoredSession();
  queryClient.clear();
  useSessionStore.getState().setSignedOut();
}
