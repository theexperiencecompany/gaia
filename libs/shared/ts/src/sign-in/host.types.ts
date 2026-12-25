/** `message` is shown to the person as it is. */
export type CodeSent = { ok: true } | { ok: false; message: string };
export type CodeChecked =
  | { ok: true; isNewUser: boolean }
  | { ok: false; message: string };

/** How the page around the card asks the API. */
export interface SignInHost {
  sendCode: (email: string) => Promise<CodeSent>;
  checkCode: (email: string, code: string) => Promise<CodeChecked>;
}
