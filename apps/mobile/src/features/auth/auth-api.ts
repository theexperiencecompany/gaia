import { apiRequest } from "@/lib/api";
import { AUTH_REDIRECT_URI, normalizeOrigin } from "@/lib/constants";
import type { Session, UserProfile } from "@/lib/session";

export interface UserMeResponse {
  user_id: string;
  email: string;
  name?: string | null;
  picture?: string | null;
}

export interface QrClaimResponse {
  token: string | null;
  dev_user?: string | null;
  user?: UserMeResponse | null;
}

interface Credentials {
  token?: string | null;
  devUser?: string | null;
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

export function toProfile(user: UserMeResponse): UserProfile {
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
  const data = await apiRequest<UserMeResponse>("/user/me", {
    origin,
    credentials,
    skipAuthFailure: true,
  });
  return toProfile(data);
}

export async function getGoogleLoginUrl(origin: string): Promise<string> {
  const path = `/oauth/login/google/mobile?redirect_uri=${encodeURIComponent(AUTH_REDIRECT_URI)}`;
  const data = await apiRequest<{ url: string }>(path, {
    origin,
    credentials: {},
    skipAuthFailure: true,
  });
  if (!data.url) throw new Error("Gaia did not return a Google sign-in URL.");
  return data.url;
}

export interface QrDevicePayload {
  device_id: string;
  device_name: string;
  device_model: string | null;
  platform: "ios" | "android";
  os_version: string | null;
}

export async function claimQrCode(
  origin: string,
  code: string,
  device?: QrDevicePayload,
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
      credentials: { token: session.token, devUser: session.devUser },
      skipAuthFailure: true,
    });
  } catch {
    // Local sign-out must succeed even if the server is unreachable.
  }
}
