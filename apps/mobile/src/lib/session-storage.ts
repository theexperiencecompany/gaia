import * as SecureStore from "expo-secure-store";
import { currentSession, type Session, useSessionStore } from "./session";

const SESSION_KEY = "gaia.mobile.session.v1";

export async function readStoredSession(): Promise<Session | null> {
  try {
    const raw = await SecureStore.getItemAsync(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<Session>;
    if (!parsed.origin || !parsed.token || !parsed.user) return null;
    return {
      origin: parsed.origin,
      token: parsed.token,
      user: parsed.user,
      onboarded: parsed.onboarded,
    };
  } catch {
    return null;
  }
}

export async function writeStoredSession(session: Session): Promise<void> {
  await SecureStore.setItemAsync(SESSION_KEY, JSON.stringify(session));
}

/**
 * Sign out because the server refused this token. A refusal that arrives late, after
 * someone signed in again, says nothing about who is signed in now.
 */
export async function endRefusedSession(token: string): Promise<void> {
  if (currentSession()?.token !== token) return;
  useSessionStore.getState().setSignedOut();
  await deleteStoredSession();
}

export async function deleteStoredSession(): Promise<void> {
  try {
    await SecureStore.deleteItemAsync(SESSION_KEY);
  } catch {
    // Best-effort: signing out must succeed even if the keychain is unavailable.
  }
}
