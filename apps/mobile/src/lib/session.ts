import { create } from "zustand";

export interface UserProfile {
  id: string;
  email: string;
  name: string;
  picture?: string | null;
}

/**
 * One signed-in identity against one API origin.
 * - Cloud / WorkOS login: `token` is the sealed session, sent as `Authorization: Bearer`.
 * - Local dev-bypass QR login: `devUser` is the bypass email, sent as `X-Dev-User`; token is null.
 */
export interface Session {
  origin: string;
  token: string | null;
  devUser: string | null;
  user: UserProfile;
}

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
