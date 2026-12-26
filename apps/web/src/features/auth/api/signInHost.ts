import { ApiError } from "@shared/api";
import type { CodeChecked, CodeSent } from "@shared/sign-in/host.types";
import { explainRefusal, OFFLINE } from "@shared/sign-in/refusals";
import { TRANSPORT_FAILURE_STATUS } from "@/lib/api/outcome";
import { authApi } from "./authApi";

function explain(error: unknown): { ok: false; message: string } {
  const isAnswer =
    error instanceof ApiError && error.status !== TRANSPORT_FAILURE_STATUS;
  const message = isAnswer
    ? explainRefusal(error.status, error.envelope ?? undefined)
    : OFFLINE;
  return { ok: false, message };
}

export const sendCode = (email: string): Promise<CodeSent> =>
  authApi.sendEmailCode(email).then(() => ({ ok: true }), explain);

export const checkCode = (email: string, code: string): Promise<CodeChecked> =>
  authApi
    .signInWithEmailCode(email, code)
    .then(({ is_new_user }) => ({ ok: true, isNewUser: is_new_user }), explain);
