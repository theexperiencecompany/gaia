import type { IpcMainEvent, IpcMainInvokeEvent } from "electron";
import { getAppOrigin, getCloudOrigin } from "./server-config";

/** Fail an invoke from a sender {@link isTrustedIpcSender} turned away. */
export function refuse(): never {
  throw new Error("Untrusted IPC sender");
}

/** True only for the renderer origins the desktop app itself loads. */
export function isTrustedIpcSender(
  event: IpcMainEvent | IpcMainInvokeEvent,
): boolean {
  const origin = event.senderFrame?.origin;
  if (!origin) return false;
  return origin === getAppOrigin() || origin === getCloudOrigin();
}
