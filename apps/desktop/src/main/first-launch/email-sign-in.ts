/**
 * Sign-in with an emailed six-digit code, from the first launch's own form.
 *
 * @module first-launch/email-sign-in
 */

import type {
  DesktopSignInResponse,
  ErrorEnvelope,
  paths,
} from "@gaia/shared/api/generated";
import type { CodeChecked, CodeSent } from "@gaia/shared/sign-in/host.types";
import { explainRefusal, OFFLINE } from "@gaia/shared/sign-in/refusals";
import { net } from "electron";
import { getApiOrigin } from "../api-origin";
import { storeSession } from "../deep-link";

const SEND_PATH = "/api/v1/oauth/login/email" satisfies keyof paths;
const VERIFY_PATH =
  "/api/v1/oauth/login/email/verify/desktop" satisfies keyof paths;

function post(path: string, body: Record<string, string>): Promise<Response> {
  return net.fetch(`${getApiOrigin()}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function explain(response: Response): Promise<string> {
  // An API that fell over may answer with anything; its words are only read off a refusal.
  const isRefusal = response.status === 400 || response.status === 429;
  const envelope = isRefusal
    ? ((await response.json()) as ErrorEnvelope)
    : undefined;
  return explainRefusal(response.status, envelope);
}

export async function sendCode(email: string): Promise<CodeSent> {
  try {
    const response = await post(SEND_PATH, { email });
    if (response.ok) return { ok: true };
    return { ok: false, message: await explain(response) };
  } catch (error) {
    console.error("[FirstLaunch] Sending a code failed:", error);
    return { ok: false, message: OFFLINE };
  }
}

/** Check a code and, when it is right, store the session it gives. */
export async function checkCode(
  email: string,
  code: string,
): Promise<CodeChecked> {
  try {
    const response = await post(VERIFY_PATH, { email, code });
    if (!response.ok) return { ok: false, message: await explain(response) };
    const signIn = (await response.json()) as DesktopSignInResponse;
    await storeSession(signIn.token);
    return { ok: true, isNewUser: signIn.is_new_user };
  } catch (error) {
    console.error("[FirstLaunch] Checking a code failed:", error);
    return { ok: false, message: OFFLINE };
  }
}
