import * as SecureStore from "expo-secure-store";
import type { Session } from "./session";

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

export async function deleteStoredSession(): Promise<void> {
  try {
    await SecureStore.deleteItemAsync(SESSION_KEY);
  } catch {
    // Best-effort: signing out must succeed even if the keychain is unavailable.
  }
}
