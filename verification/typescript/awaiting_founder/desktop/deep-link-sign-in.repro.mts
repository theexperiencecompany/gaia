// Repro (desktop.auth_callback_only_for_own_signin): a gaia://auth/callback?token=... link stores
// the token as the session cookie though this app never started a sign-in. Real handleDeepLink;
// electron is the verification stand-in. Run from verification/typescript on the M4:
//   node --import tsx --import ./loader/register.mjs ./awaiting_founder/desktop/deep-link-sign-in.repro.mts
import { handleDeepLink } from "../../../../apps/desktop/src/main/deep-link.ts";
import { cookiesSet } from "../../shims/electron.ts";

const loaded: string[] = [];
const sent: string[] = [];
const mainWindow = {
  isDestroyed: () => false,
  loadURL: (url: string) => loaded.push(url),
  webContents: { send: (channel: string) => sent.push(channel) },
};

// No sign-in was started in this app: nothing in the process asked the browser to sign in.
const attackerToken = "ATTACKER-ACCOUNT-TOKEN";
await handleDeepLink(`gaia://auth/callback?token=${attackerToken}`, mainWindow as never);

console.log("cookies stored:", JSON.stringify(cookiesSet));
console.log("main window loaded:", JSON.stringify(loaded));
console.log(
  cookiesSet.some((cookie) => cookie.value === attackerToken)
    ? "REPRODUCED: the app stored a session token it never asked for and moved to the chat as that account"
    : "not reproduced",
);
process.exit(0);
