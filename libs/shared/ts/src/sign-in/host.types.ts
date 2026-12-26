import type { DesktopServerConnectResult } from "../desktop-tools/types";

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

/** The desktop app can run on a GAIA somebody hosts themselves. */
export interface ServerHost {
  /** The server the app runs on now, or null on GAIA Cloud. */
  current: {
    origin: string;
    isUnreachable: boolean;
    useCloud: () => void;
  } | null;
  /** Once it answers, the app restarts on it. */
  connect: (address: string) => Promise<DesktopServerConnectResult>;
}
