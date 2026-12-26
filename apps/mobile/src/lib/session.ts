import { create } from "zustand";

export interface UserProfile {
  id: string;
  email: string;
  name: string;
  picture?: string | null;
  /** When the account is erased, once its owner deleted it; until then only restore is open. */
  eraseAfter?: string | null;
}

/**
 * One signed-in identity against one API origin. `token` is sent as `Authorization: Bearer`:
 * the phone's own token, however it signed in.
 */
export interface Session {
  origin: string;
  token: string;
  user: UserProfile;
  /** Known to have finished onboarding, so opening the app need not ask the server. */
  onboarded?: boolean;
}

const PHONE_TOKEN_PREFIX = "gmd_";

/** Whether a token is a phone's own, which the web lists and can end, not a sign-in provider's session. */
export const isPhoneToken = (token: string): boolean =>
  token.startsWith(PHONE_TOKEN_PREFIX);

/** Whether two sessions are the same person on the same server; a renewed token changes nothing. */
export const isSamePerson = (a: Session | null, b: Session | null): boolean =>
  a?.origin === b?.origin && a?.user.id === b?.user.id;

/** Names the person a session is of, for telling whose something saved on this phone is. */
export const personOf = ({ origin, user }: Session): string =>
  `${origin} ${user.id}`;

/** Call back in the same tick another person, or no one, takes the session's place; returns the stop. */
export const onPersonChange = (changed: () => void): (() => void) =>
  useSessionStore.subscribe(({ session }, previous) => {
    if (!isSamePerson(session, previous.session)) changed();
  });

export type SessionStatus = "loading" | "signedOut" | "signedIn";

interface SessionState {
  status: SessionStatus;
  session: Session | null;
  setLoading: () => void;
  setSession: (session: Session) => void;
  setUser: (user: UserProfile) => void;
  setSignedOut: () => void;
}

export const useSessionStore = create<SessionState>((set) => ({
  status: "loading",
  session: null,
  setLoading: () => set({ status: "loading" }),
  setSession: (session) => set({ status: "signedIn", session }),
  setUser: (user) =>
    set((state) =>
      state.session ? { session: { ...state.session, user } } : state,
    ),
  setSignedOut: () => set({ status: "signedOut", session: null }),
}));

export function currentSession(): Session | null {
  return useSessionStore.getState().session;
}
