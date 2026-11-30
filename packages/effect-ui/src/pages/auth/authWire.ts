import { Option, Schema } from "effect";
import type { ApiError } from "../../services/Api";
import { LOGIN_COPY } from "./authContent";

/**
 * The auth endpoints' wire shapes: the success body both `POST /auth/login`
 * and `POST /auth/signup` answer, and the pieces `getLocalAuthError` reads from
 * a failure. `Api.request` keeps a failed response's body in `ApiError.message`,
 * so the `ErrorEnvelope` is parsed here, at the boundary, rather than in a page.
 */

const SessionUser = Schema.Struct({
  user_id: Schema.String,
  email: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

export const SessionResponse = Schema.Struct({ user: SessionUser });

export type SessionResponse = typeof SessionResponse.Type;

const ErrorEnvelope = Schema.Struct({
  code: Schema.optionalKey(Schema.NullOr(Schema.String)),
  message: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

export interface LocalAuthFailure {
  readonly status: number;
  readonly code: string | undefined;
  readonly message: string | undefined;
}

const envelope = (body: string): Option.Option<typeof ErrorEnvelope.Type> => {
  let json: unknown;
  try {
    json = JSON.parse(body);
  } catch {
    return Option.none();
  }
  return Schema.decodeUnknownOption(ErrorEnvelope)(json);
};

export const localAuthFailure = (error: ApiError): LocalAuthFailure =>
  Option.match(envelope(error.message), {
    onNone: () => ({
      status: error.status,
      code: undefined,
      message: undefined,
    }),
    onSome: (value) => ({
      status: error.status,
      code: value.code ?? undefined,
      message: value.message ?? undefined,
    }),
  });

/** The error codes `POST /auth/signup` narrows on, as `errorCodes.ts` names them. */
export const AUTH_ERROR_CODES = {
  registrationClosed: "registration_closed",
  inviteInvalid: "invite_invalid",
} as const;

/** React's `LoginForm` copy: a 401 is a rejected password, everything else is generic. */
export const loginErrorMessage = (error: ApiError): string =>
  error.status === 401
    ? LOGIN_COPY.invalidCredentials
    : LOGIN_COPY.genericError;
