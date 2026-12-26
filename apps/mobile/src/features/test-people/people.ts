import type { QrClaimResponse } from "@gaia/shared/api/generated";
import { toProfile } from "@/features/auth/auth-api";
import { persistSession } from "@/features/auth/auth-store";
import { ApiError, apiRequest } from "@/lib/api";
import { getDeviceInfo } from "@/lib/device-info";
import type { Session } from "@/lib/session";
import { TEST_ORIGIN } from "@/lib/test-server";

/** The people the test server makes, each kept there in one state of the app. */
export const TEST_PEOPLE = [
  { id: "new", label: "New person", detail: "Starts onboarding" },
  { id: "paying", label: "Paying", detail: "Has Pro, bought with Apple" },
  { id: "ended", label: "Plan ended", detail: "Had Pro, and it ran out" },
  {
    id: "paid_elsewhere",
    label: "Paid on another account",
    detail: "This Apple Account pays for someone else",
  },
] as const;

export type TestPersonId = (typeof TEST_PEOPLE)[number]["id"];

/** Making someone from nothing buys their plan and seeds their chats. */
const READY_WITHIN_MS = 30_000;

/** Sign this phone in as a test person; starting over deletes them and makes them new first. */
export async function signInAsTestPerson(
  id: TestPersonId,
  { startOver }: { startOver: boolean },
): Promise<Session> {
  if (!TEST_ORIGIN) throw new Error("This app knows no test server.");
  const { token, user } = await apiRequest<QrClaimResponse>(
    `/dev/personas/${id}/sign-in`,
    {
      method: "POST",
      body: { phone: await getDeviceInfo(), start_over: startOver },
      origin: TEST_ORIGIN,
      credentials: {},
      skipAuthFailure: true,
      timeoutMs: READY_WITHIN_MS,
    },
  ).catch((error: unknown) => {
    if (error instanceof ApiError && error.status === 0)
      throw new Error(
        "Couldn't reach the test server. Is Tailscale on, on this phone?",
      );
    throw error;
  });
  return persistSession({ origin: TEST_ORIGIN, token, user: toProfile(user) });
}
