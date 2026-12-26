import type {
  AuthenticatedUserResponse,
  MobileLoginProvider,
  MobileLoginUrlResponse,
  PhoneIdentity,
  PhoneLinkResponse,
  QrClaimResponse,
} from "@gaia/shared/api/generated";
import { apiRequest } from "@/lib/api";
import { AUTH_REDIRECT_URI, normalizeOrigin } from "@/lib/constants";
import type { UserProfile } from "@/lib/session";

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
    "user_id" | "email" | "name" | "picture" | "deletion"
  >,
): UserProfile {
  const email = user.email ?? "";
  return {
    id: user.user_id ?? email,
    email,
    name: displayNameFor({ name: user.name, email }),
    picture: user.picture ?? null,
    eraseAfter: user.deletion?.erase_after ?? null,
  };
}

export async function fetchMe(
  origin: string,
  credentials: Credentials,
  timeoutMs?: number,
): Promise<UserProfile> {
  const data = await apiRequest<AuthenticatedUserResponse>("/user/me", {
    origin,
    credentials,
    skipAuthFailure: true,
    timeoutMs,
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

/** Trade the session an Apple or Google sign-in gave for a token of this phone's own. */
export async function linkPhone(
  origin: string,
  sessionToken: string,
  phone: PhoneIdentity,
): Promise<string> {
  const { token } = await apiRequest<PhoneLinkResponse>("/mobile-auth/link", {
    method: "POST",
    body: phone,
    origin,
    credentials: { token: sessionToken },
    skipAuthFailure: true,
  });
  return token;
}

export async function claimQrCode(
  origin: string,
  code: string,
  device: PhoneIdentity,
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
