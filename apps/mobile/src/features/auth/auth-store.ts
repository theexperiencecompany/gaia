import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import { AppState } from "react-native";
import { chatDb } from "@/features/chat/chat-db";
import { clearChats } from "@/features/chat/chat-stores";
import { forgetDrafts } from "@/features/chat/draft-store";
import { ApiError } from "@/lib/api";
import { AUTH_REDIRECT_URI, CLOUD_API_ORIGIN } from "@/lib/constants";
import { getDeviceInfo } from "@/lib/device-info";
import { holdWhile } from "@/lib/holds";
import { queryClient } from "@/lib/query-client";
import {
  currentSession,
  isPhoneToken,
  isSamePerson,
  personOf,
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
  linkPhone,
  toProfile,
} from "./auth-api";
import { oweSignOut, settleSignOuts } from "./owed-sign-outs";
import { parseOrigins } from "./qr-payload";

const VERIFY_TIMEOUT_MS = 8000;

WebBrowser.maybeCompleteAuthSession();

/** Forget everything of the last person on this phone: chats, the message being written, what was fetched. */
function forgetPerson(): void {
  queryClient.clear();
  clearChats();
  forgetDrafts();
}

/** Whether what this phone saved is someone else's. An older version did not say whose; it is the person's it kept signed in. */
function isAnothers(session: Session): boolean {
  const owner = chatDb.owner();
  return owner !== null && owner !== personOf(session);
}

// In the same tick as the change, so nothing of the last person's is fetched or saved in between.
useSessionStore.subscribe(({ session, status }, previous) => {
  if (status === "loading") return;
  const wasLoading = previous.status === "loading" && !previous.session;
  // The app may have been closed after a new person was stored and before the last one's was cleared.
  const isKept =
    session !== null &&
    (wasLoading
      ? !isAnothers(session)
      : isSamePerson(session, previous.session));
  if (!isKept) forgetPerson();
  if (session && (wasLoading || !isKept)) chatDb.setOwner(personOf(session));
});

/** Sign this phone in, ending whoever was signed in before. */
export async function persistSession(session: Session): Promise<Session> {
  const replaced = currentSession();
  if (replaced && !isSamePerson(replaced, session)) await oweSignOut(replaced);
  await writeStoredSession(session);
  useSessionStore.getState().setSession(session);
  settleSignOuts().catch((error: unknown) =>
    console.warn("[auth] could not finish a sign-out:", error),
  );
  return session;
}

/** Resolves the next time the app is in front, which is only ever on an unlocked phone. */
const nextInFront = () =>
  new Promise<void>((resolve) => {
    const subscription = AppState.addEventListener("change", (state) => {
      if (state !== "active") return;
      subscription.remove();
      resolve();
    });
  });

/** Read the saved session; an app started behind a locked screen waits, or its owner would find themselves signed out. */
async function readSessionOnceUnlocked(): Promise<Session | null> {
  try {
    return await readStoredSession();
  } catch (error) {
    console.warn("[auth] could not read the saved sign-in:", error);
    if (AppState.currentState === "active") return null;
  }
  await nextInFront();
  return readSessionOnceUnlocked();
}

/** Load the saved session at launch, then refresh the profile in the background. */
export const restoreSession = (): Promise<void> => holdWhile(restore());

async function restore(): Promise<void> {
  const stored = await readSessionOnceUnlocked();
  if (!stored) {
    useSessionStore.getState().setSignedOut();
    return;
  }
  useSessionStore.getState().setSession(stored);
  try {
    const user = await fetchMe(stored.origin, { token: stored.token });
    // A phone that signed in with Apple or Google before phones got their own token.
    const token = isPhoneToken(stored.token)
      ? stored.token
      : await linkPhone(stored.origin, stored.token, await getDeviceInfo());
    if (currentSession()?.token !== stored.token) {
      // Signed out or someone else signed in meanwhile: the new token must not stay valid.
      if (token !== stored.token) {
        await oweSignOut({ ...stored, token });
        await settleSignOuts();
      }
      return;
    }
    await persistSession({
      ...stored,
      token,
      user: { ...stored.user, ...user },
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      await endRefusedSession(stored.token);
    }
  }
}

/** Finish an Apple or Google sign-in: the session it gave is traded for this phone's own token and dropped. */
export async function signInWithToken(token: string): Promise<Session> {
  const origin = CLOUD_API_ORIGIN;
  const user = await fetchMe(origin, { token });
  return persistSession({
    origin,
    token: await linkPhone(origin, token, await getDeviceInfo()),
    user,
  });
}

const inflightQrClaims = new Map<string, Promise<Session>>();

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
  return persistSession({
    origin,
    token: claim.token,
    user: toProfile(claim.user),
  });
}

/** Re-check the stored session: a revoked token signs the phone out, a deleted account locks it. */
export async function verifySession(): Promise<void> {
  const session = useSessionStore.getState().session;
  if (!session) return;
  try {
    const { eraseAfter } = await fetchMe(
      session.origin,
      { token: session.token },
      VERIFY_TIMEOUT_MS,
    );
    if (eraseAfter !== (session.user.eraseAfter ?? null)) {
      queryClient.removeQueries();
      await markDeletion(eraseAfter ?? null);
    }
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      await endRefusedSession(session.token);
    }
  }
}

/** Lock this phone into the restore screen, or open it again; the caller drops what was read before. */
export async function markDeletion(eraseAfter: string | null): Promise<void> {
  const session = useSessionStore.getState().session;
  if (!session) return;
  await persistSession({ ...session, user: { ...session.user, eraseAfter } });
}

const PROVIDER_NAMES: Record<LoginProvider, string> = {
  apple: "Apple",
  google: "Google",
};

let providerSignIn: Promise<Session | null> | null = null;

/** The Apple or Google sign-in this app is waiting to come back, if any. */
export const providerSignInUnderWay = (): Promise<Session | null> | null =>
  providerSignIn;

/** Sign in on the provider's own page. Resolves to null when the user dismisses it. */
export function signInWithProvider(
  provider: LoginProvider,
): Promise<Session | null> {
  const attempt = openProviderSignIn(provider).finally(() => {
    if (providerSignIn === attempt) providerSignIn = null;
  });
  providerSignIn = attempt;
  return attempt;
}

async function openProviderSignIn(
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
  return signInWithToken(token);
}

/** Sign this phone out at once; false when its server could not be told yet, which settleSignOuts retries. */
export async function signOut(): Promise<boolean> {
  const session = useSessionStore.getState().session;
  if (session) await oweSignOut(session);
  await deleteStoredSession();
  useSessionStore.getState().setSignedOut();
  return settleSignOuts();
}
