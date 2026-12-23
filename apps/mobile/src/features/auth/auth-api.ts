import type {
  AuthenticatedUserResponse,
  MobileLoginProvider,
  MobileLoginUrlResponse,
  QrClaimRequest,
  QrClaimResponse,
} from "@gaia/shared/api/generated";
import { apiRequest } from "@/lib/api";
import { AUTH_REDIRECT_URI, normalizeOrigin } from "@/lib/constants";
import type { Session, UserProfile } from "@/lib/session";

interface Credentials {
  token?: string | null;
}

export function displayNameFor(user: {
  name?: string | null;
  email: string;
}): string {
  const explicit = user.name?.trim();
  if (explicit) return explicit;
  const local = user.email.split("@")[0] ?? "";
  const cleaned = local
    .replace(/^delivered\+/, "")
    .replace(/[._-]+/g, " ")
    .trim();
  if (!cleaned) return "there";
  return cleaned.replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function toProfile(
  user: Pick<
    AuthenticatedUserResponse,
    "user_id" | "email" | "name" | "picture"
  >,
): UserProfile {
  const email = user.email ?? "";
  return {
    id: user.user_id ?? email,
    email,
    name: displayNameFor({ name: user.name, email }),
    picture: user.picture ?? null,
  };
}

export async function fetchMe(
  origin: string,
  credentials: Credentials,
): Promise<UserProfile> {
  const data = await apiRequest<AuthenticatedUserResponse>("/user/me", {
    origin,
    credentials,
    skipAuthFailure: true,
  });
  return toProfile(data);
}

export type LoginProvider = MobileLoginProvider;

export async function getProviderLoginUrl(
  provider: LoginProvider,
  origin: string,
): Promise<string> {
  const path = `/oauth/login/${provider}/mobile?redirect_uri=${encodeURIComponent(AUTH_REDIRECT_URI)}`;
  const data = await apiRequest<MobileLoginUrlResponse>(path, {
    origin,
    credentials: {},
    skipAuthFailure: true,
  });
  if (!data.url) throw new Error("GAIA did not return a sign-in page.");
  return data.url;
}

export type QrDevicePayload = Omit<QrClaimRequest, "code">;

export async function claimQrCode(
  origin: string,
  code: string,
  device: QrDevicePayload,
  timeoutMs = 4000,
): Promise<QrClaimResponse> {
  return apiRequest<QrClaimResponse>("/mobile-auth/qr/claim", {
    method: "POST",
    body: { code, ...device },
    origin: normalizeOrigin(origin),
    credentials: {},
    skipAuthFailure: true,
    timeoutMs,
  });
}

export async function logoutSession(session: Session): Promise<void> {
  try {
    await apiRequest("/oauth/logout", {
      method: "POST",
      origin: session.origin,
      credentials: { token: session.token },
      skipAuthFailure: true,
    });
  } catch {
    // Local sign-out must succeed even if the server is unreachable.
  }
}
