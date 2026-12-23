import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import { clearChats } from "@/features/chat/chat-stores";
import { ApiError, apiRequest } from "@/lib/api";
import {
  AUTH_REDIRECT_URI,
  CLOUD_API_ORIGIN,
  normalizeOrigin,
} from "@/lib/constants";
import { getDeviceInfo } from "@/lib/device-info";
import { queryClient } from "@/lib/query-client";
import { type Session, useSessionStore } from "@/lib/session";
import {
  deleteStoredSession,
  readStoredSession,
  writeStoredSession,
} from "@/lib/session-storage";
import {
  claimQrCode,
  fetchMe,
  getProviderLoginUrl,
  type LoginProvider,
  toProfile,
} from "./auth-api";
import { oweSignOut, settleSignOuts } from "./owed-sign-outs";

WebBrowser.maybeCompleteAuthSession();

// However a session ends (signed out, unlinked, refused), nothing of its chats stays on the phone.
useSessionStore.subscribe(({ status }, previous) => {
  if (status !== "signedOut" || previous.status === "signedOut") return;
  queryClient.clear();
  clearChats();
});

async function persist(session: Session): Promise<Session> {
  await writeStoredSession(session);
  useSessionStore.getState().setSession(session);
  return session;
}

/** Sign in as a session's user; the chats on this phone go when they are someone else's. */
async function startSession(session: Session): Promise<Session> {
  const previous = useSessionStore.getState().session;
  if (previous && previous.user.id !== session.user.id) {
    queryClient.clear();
    clearChats();
  }
  return persist(session);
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
    const user = await fetchMe(stored.origin, { token: stored.token });
    await persist({ ...stored, user: { ...stored.user, ...user } });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      await deleteStoredSession();
      useSessionStore.getState().setSignedOut();
    }
  }
}

/** Exchange a WorkOS mobile-login token (Apple or Google) for a persisted session. */
export async function signInWithToken(
  token: string,
  origin: string = CLOUD_API_ORIGIN,
): Promise<Session> {
  const cleanOrigin = normalizeOrigin(origin);
  const user = await fetchMe(cleanOrigin, { token });
  return startSession({ origin: cleanOrigin, token, user });
}

const inflightQrClaims = new Map<string, Promise<Session>>();

/** QR `api` may list several origins ("primary,fallback"); try them in order. */
function parseOrigins(origin: string): string[] {
  const seen = new Set<string>();
  const origins: string[] = [];
  for (const part of origin.split(",")) {
    const clean = normalizeOrigin(part.trim());
    if (clean && !seen.has(clean)) {
      seen.add(clean);
      origins.push(clean);
    }
  }
  return origins.length > 0 ? origins : [CLOUD_API_ORIGIN];
}

/**
 * Claim a one-time QR code from web chat against the origins the QR named.
 * De-duplicated per code so a remounted screen never consumes the code twice.
 */
export function completeQrLogin(
  origin: string,
  code: string,
): Promise<Session> {
  const origins = parseOrigins(origin);
  const key = `${origins.join(",")}:${code}`;
  const existing = inflightQrClaims.get(key);
  if (existing) return existing;
  const claim = claimQrLogin(origins, code).finally(() => {
    inflightQrClaims.delete(key);
  });
  inflightQrClaims.set(key, claim);
  return claim;
}

async function claimQrLogin(origins: string[], code: string): Promise<Session> {
  const device = await getDeviceInfo();
  let claim: Awaited<ReturnType<typeof claimQrCode>> | null = null;
  let origin = origins[0];
  let lastError: unknown = null;
  for (const candidate of origins) {
    try {
      claim = await claimQrCode(candidate, code, device);
      origin = candidate;
      break;
    } catch (error) {
      lastError = error;
      // Only an unreachable origin falls through to the fallback; a 4xx is about the code itself.
      if (!(error instanceof ApiError) || error.status !== 0) throw error;
    }
  }
  if (!claim) {
    throw lastError instanceof Error
      ? lastError
      : new Error("Could not reach GAIA. Check your connection and try again.");
  }
  return startSession({
    origin,
    token: claim.token,
    user: toProfile(claim.user),
  });
}

/** Re-check the stored session; a revoked/expired device token signs the phone out. */
export async function verifySession(): Promise<void> {
  const session = useSessionStore.getState().session;
  if (!session) return;
  try {
    await apiRequest("/user/me", {
      origin: session.origin,
      credentials: { token: session.token },
      skipAuthFailure: true,
      timeoutMs: 8000,
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      await deleteStoredSession();
      useSessionStore.getState().setSignedOut();
    }
  }
}

const PROVIDER_NAMES: Record<LoginProvider, string> = {
  apple: "Apple",
  google: "Google",
};

/** Sign in on the provider's own page. Returns null when the user dismisses it. */
export async function signInWithProvider(
  provider: LoginProvider,
): Promise<Session | null> {
  const name = PROVIDER_NAMES[provider];
  const authUrl = await getProviderLoginUrl(provider, CLOUD_API_ORIGIN);
  const result = await WebBrowser.openAuthSessionAsync(
    authUrl,
    AUTH_REDIRECT_URI,
  );
  if (result.type !== "success" || !result.url) return null;
  const parsed = Linking.parse(result.url);
  const error = parsed.queryParams?.error;
  if (typeof error === "string" && error.length > 0) {
    throw new Error(`${name} sign-in failed: ${error}`);
  }
  const token = parsed.queryParams?.token;
  if (typeof token !== "string" || token.length === 0) {
    throw new Error(`${name} sign-in did not return a session.`);
  }
  return signInWithToken(token, CLOUD_API_ORIGIN);
}

/** Sign this phone out at once; false when its server could not be told yet, which settleSignOuts retries. */
export async function signOut(): Promise<boolean> {
  const session = useSessionStore.getState().session;
  if (session) await oweSignOut(session);
  await deleteStoredSession();
  useSessionStore.getState().setSignedOut();
  return settleSignOuts();
}
