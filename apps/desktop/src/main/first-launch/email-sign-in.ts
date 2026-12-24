/**
 * Sign-in with an emailed six-digit code, from the first launch's own form.
 *
 * @module first-launch/email-sign-in
 */

import type { components, paths } from "@gaia/shared/api/generated";
import { net } from "electron";
import type { CodeChecked, CodeSent } from "../../first-launch-api";
import { getApiOrigin } from "../api-origin";
import { storeSession } from "../deep-link";

const SEND_PATH = "/api/v1/oauth/login/email/desktop" satisfies keyof paths;
const VERIFY_PATH =
  "/api/v1/oauth/login/email/desktop/verify" satisfies keyof paths;

type SignIn = components["schemas"]["DesktopSignInResponse"];
type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];

const OFFLINE = "I can’t reach GAIA. Check your internet and try again.";
const BROKEN = "Something went wrong on my side. Try again, or use Google.";
const ODD_EMAIL = "That email doesn’t look right.";
const TOO_MANY = "Too many tries. Wait a while, or use Google.";

function post(path: string, body: Record<string, string>): Promise<Response> {
  return net.fetch(`${getApiOrigin()}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** What to tell the person. The API's own words are only used where it wrote them for people. */
async function explain(response: Response): Promise<string> {
  if (response.status === 422) return ODD_EMAIL;
  if (response.status !== 400 && response.status !== 429) return BROKEN;
  const { message, code } = (await response.json()) as ErrorEnvelope;
  if (code?.startsWith("email_code_")) return message;
  return response.status === 429 ? TOO_MANY : BROKEN;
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
    const signIn = (await response.json()) as SignIn;
    await storeSession(signIn.token);
    return { ok: true, isNewUser: signIn.is_new_user };
  } catch (error) {
    console.error("[FirstLaunch] Checking a code failed:", error);
    return { ok: false, message: OFFLINE };
  }
}
