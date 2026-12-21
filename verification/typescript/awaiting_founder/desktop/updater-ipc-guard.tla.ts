/**
 * Rule (desktop.every_ipc_handler_guarded): every IPC handler, the update handlers included,
 * checks the sender before acting; a frame from outside the app's own origins is refused.
 *
 * Covers apps/desktop/src/main/updater.ts:70-71 (setupUpdater registers updateGetState and
 * updateRestart), against apps/desktop/src/main/ipc.ts:62 where all nineteen other handlers
 * open with `if (!isTrustedIpcSender(event)) return refuse()`. A handler that answers any frame
 * lets a foreign page in a window read the update state and ask the app to restart into an
 * update. Electron is a stand-in (loader/register.mjs): ipcMain keeps the handlers so the model
 * can call them as a renderer frame would.
 *
 * STATUS: VIOLATED on the real code (first call from a foreign frame is answered). Lives in
 * awaiting_founder/ (outside CI's glob) until the handlers are guarded. Once guarded, this model
 * reaches settings.ts, which reads the disk with fs; TLA-ts refuses that, so the model then
 * needs the sender check split from settings (see the report).
 *
 * Mutant: not needed (the real code violates it); the guard added by hand to updateGetState
 * (`if (!isTrustedIpcSender(event)) throw new Error("Untrusted IPC sender")`) makes
 * `updateGetState` pass, which shows the check can pass.
 *
 * Bounds: both update channels, three frame origins, any number of calls.
 */

import type { IPC } from "../../../../apps/desktop/src/ipc-channels";
import { setupUpdater } from "../../../../apps/desktop/src/main/updater";
import { handlers } from "../../shims/electron";

setupUpdater();

type Channel = typeof IPC.updateGetState | typeof IPC.updateRestart;
type FrameOrigin =
  | "https://evil.example"
  | "http://localhost:3000.evil.example"
  | "none";

/** Calls a foreign frame made that were processed instead of refused. */
let processedForeignCalls = 0;

/** A renderer frame from outside the app's origins calls an update channel. */
export const callFrom = (channel: Channel, origin: FrameOrigin) => {
  const handler = handlers.get(channel);
  if (handler === undefined) return;
  const event = { senderFrame: origin === "none" ? null : { origin } };
  try {
    handler(event);
    processedForeignCalls += 1;
  } catch (error) {
    const refused =
      error instanceof Error && error.message.includes("Untrusted");
    if (!refused) processedForeignCalls += 1;
  }
};

export const foreignFramesAreRefused = () => processedForeignCalls === 0;
