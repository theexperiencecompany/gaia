export type SignInPage = "terms" | "privacy";

/** `message` is shown to the person as it is. */
export type CodeSent = { ok: true } | { ok: false; message: string };
export type CodeChecked =
  | { ok: true; isNewUser: boolean }
  | { ok: false; message: string };

/** What the page around the card does for it. */
export interface SignInHost {
  sendCode: (email: string) => Promise<CodeSent>;
  checkCode: (email: string, code: string) => Promise<CodeChecked>;
  signInWithGoogle: () => void;
  openPage: (page: SignInPage) => void;
}
