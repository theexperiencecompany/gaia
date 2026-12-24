import * as SecureStore from "expo-secure-store";
import { ApiError, apiRequest } from "@/lib/api";
import type { Session } from "@/lib/session";

const OWED_KEY = "gaia.mobile.owed-sign-outs.v1";
const SIGN_OUT_TIMEOUT_MS = 8000;

/** A sign-in this phone ended that its server has not confirmed yet. */
type OwedSignOut = Pick<Session, "origin" | "token">;

async function readOwed(): Promise<OwedSignOut[]> {
  const raw = await SecureStore.getItemAsync(OWED_KEY);
  return raw ? (JSON.parse(raw) as OwedSignOut[]) : [];
}

const writeOwed = (owed: readonly OwedSignOut[]) =>
  owed.length > 0
    ? SecureStore.setItemAsync(OWED_KEY, JSON.stringify(owed))
    : SecureStore.deleteItemAsync(OWED_KEY);

/** Whether the server no longer accepts the token: it ended it now, or had already. */
async function endedOnServer({ origin, token }: OwedSignOut): Promise<boolean> {
  try {
    await apiRequest("/user/logout", {
      method: "POST",
      origin,
      credentials: { token },
      skipAuthFailure: true,
      timeoutMs: SIGN_OUT_TIMEOUT_MS,
    });
    return true;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return true;
    console.warn("[auth] the server has not ended this sign-in yet:", error);
    return false;
  }
}

// One at a time, so two writers never drop each other's entry.
let last: Promise<unknown> = Promise.resolve();

function inTurn<T>(work: () => Promise<T>): Promise<T> {
  const next = last.then(work, work);
  last = next;
  return next;
}

async function settle(owed: readonly OwedSignOut[]): Promise<boolean> {
  if (owed.length === 0) return true;
  const ended = await Promise.all(owed.map(endedOnServer));
  const left = owed.filter((_, index) => !ended[index]);
  await writeOwed(left);
  return left.length === 0;
}

/** Remember that the server must end this sign-in; kept until it does, across restarts. */
export const oweSignOut = ({ origin, token }: Session): Promise<void> =>
  inTurn(async () => writeOwed([...(await readOwed()), { origin, token }]));

/** Ask the server again to end every sign-in it still owes; false while one is left. */
export const settleSignOuts = (): Promise<boolean> =>
  inTurn(async () => settle(await readOwed()));
