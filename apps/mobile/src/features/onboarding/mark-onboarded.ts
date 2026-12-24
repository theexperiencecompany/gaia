import { useSessionStore } from "@/lib/session";
import { writeStoredSession } from "@/lib/session-storage";

/** Remember on this phone that the signed-in user is past onboarding. */
export async function markOnboarded(): Promise<void> {
  const { session, setSession } = useSessionStore.getState();
  if (!session || session.onboarded) return;
  const next = { ...session, onboarded: true };
  setSession(next);
  await writeStoredSession(next);
}
