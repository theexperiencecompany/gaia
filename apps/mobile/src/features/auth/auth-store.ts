import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import { clearChats } from "@/features/chat/chat-stores";
import { useDraftStore } from "@/features/chat/draft-store";
import { ApiError, apiRequest } from "@/lib/api";
import {
  AUTH_REDIRECT_URI,
  CLOUD_API_ORIGIN,
  normalizeOrigin,
} from "@/lib/constants";
import { getDeviceInfo } from "@/lib/device-info";
import { queryClient } from "@/lib/query-client";
import {
  currentSession,
  isSamePerson,
  type Session,
  useSessionStore,
} from "@/lib/session";
import {
  deleteStoredSession,
  endRefusedSession,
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

/** Forget everything of the last person on this phone: chats, the message being written, what was fetched. */
function forgetPerson(): void {
  queryClient.clear();
  clearChats();
  useDraftStore.setState(useDraftStore.getInitialState(), true);
}

// In the same tick as the change, so nothing of the last person's is fetched or saved in between.
useSessionStore.subscribe(({ session, status }, previous) => {
  const wasLoading = previous.status === "loading" && !previous.session;
  // What the phone saved is the restored person's own; without one, it is nobody's.
  if (wasLoading && status !== "signedOut") return;
  if (wasLoading || !isSamePerson(session, previous.session)) forgetPerson();
});

async function persist(session: Session): Promise<Session> {
  const replaced = currentSession();
  if (replaced && !isSamePerson(replaced, session)) await oweSignOut(replaced);
  await writeStoredSession(session);
  useSessionStore.getState().setSession(session);
  settleSignOuts().catch((error: unknown) =>
    console.warn("[auth] could not finish a sign-out:", error),
  );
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
    const user = await fetchMe(stored.origin, { token: stored.token });
    if (currentSession()?.token !== stored.token) return;
    await persist({ ...stored, user: { ...stored.user, ...user } });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      await endRefusedSession(stored.token);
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
  return persist({ origin: cleanOrigin, token, user });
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
  return persist({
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
      await endRefusedSession(session.token);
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
