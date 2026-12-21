// Probe (desktop.session_rotation_not_logout, desktop.logout_while_closed_reconciled): the real
// registerBridgeLogoutHook against the electron stand-in's cookie jar events. The host's two
// teardown calls are recorded (not run). Run from verification/typescript:
//   node --import tsx --import ./loader/register.mjs ./probes/desktop/logout-hook.probe.mts
import { cookieListeners } from "../../shims/electron.ts";

const { getBridgeHost } = await import("../../../../apps/desktop/src/main/bridge/host.ts");
const { registerBridgeLogoutHook } = await import("../../../../apps/desktop/src/main/bridge/logout-hook.ts");
const { getSessionCookieName } = await import("../../../../apps/desktop/src/main/server-config.ts");

const host = getBridgeHost();
const teardowns: string[] = [];
let reconciles = 0;
host.unbindAndReset = async (reason: string) => void teardowns.push(reason);
host.reconcileUserBinding = async () => void (reconciles += 1);

registerBridgeLogoutHook();
const cookie = getSessionCookieName();
const fire = (name: string, cause: string, removed: boolean) => {
  teardowns.length = 0;
  for (const listener of cookieListeners) listener({}, { name }, cause, removed);
  return teardowns.length;
};

let wrong = 0;
const check = (what: string, got: number, want: number) => {
  if (got !== want) wrong += 1;
  console.log(`${got === want ? "ok   " : "WRONG"} ${what}: ${got} teardown(s) (wanted ${want})`);
};
console.log(`launch reconcile ran ${reconciles} time(s) at registration`);
if (reconciles !== 1) wrong += 1;
check("session cookie rotated (overwrite)", fire(cookie, "overwrite", true), 0);
check("session cookie rotated (expired-overwrite)", fire(cookie, "expired-overwrite", true), 0);
check("new session cookie inserted", fire(cookie, "explicit", false), 0);
check("session cookie removed (explicit sign-out)", fire(cookie, "explicit", true), 1);
check("session cookie expired", fire(cookie, "expired", true), 1);
check("another cookie removed", fire("other", "explicit", true), 0);
console.log(wrong === 0 ? "HOLDS" : `${wrong} probe(s) answered wrongly`);
process.exit(0);
