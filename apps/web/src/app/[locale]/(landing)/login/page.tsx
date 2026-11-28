import type { Metadata } from "next";

import {
  EffectAuthLoginBranch,
  EffectAuthRedirectBranch,
} from "@/components/effect/EffectAuthBranch";
import { RedirectLoader } from "@/components/shared/RedirectLoader";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { resolveInstanceAuthMode } from "@/features/auth/api/serverSetupStatusApi";
import { AuthShell } from "@/features/auth/components/AuthShell";
import { LoginForm } from "@/features/auth/components/LoginForm";
import { apiBaseUrl } from "@/lib/api/client";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Login",
  description:
    "Sign in to your GAIA account. Access your personal AI assistant to manage tasks, emails, calendar, goals, and boost your productivity.",
  path: "/login",
  keywords: ["GAIA Login", "Sign In", "Account Access", "User Login"],
  noIndex: true,
});

/** The `?effect=1` preview's API origin, the same base the other ports use. */
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ return_url?: string; effect?: string }>;
}) {
  const { return_url: returnUrl, effect } = await searchParams;
  // Only accept relative paths starting with `/` and a non-slash, non-backslash
  // character. Rejects `//evil.com` and `/\evil.com` (browsers normalize `\`
  // to `/`, making the latter protocol-relative).
  const safeReturnUrl =
    returnUrl && /^\/[^/\\]/.test(returnUrl) ? returnUrl : undefined;
  // Self-host instances run local email/password auth; everything else keeps
  // the classic WorkOS OAuth redirect.
  const authMode = await resolveInstanceAuthMode();
  if (authMode === "local") {
    return effect === "1" && EFFECT_UI_ENABLED ? (
      <EffectAuthLoginBranch apiBaseUrl={API_BASE_URL} />
    ) : (
      <AuthShell
        title="Welcome back"
        subtitle="Sign in to your self-hosted GAIA instance."
      >
        <LoginForm safeReturnUrl={safeReturnUrl} />
      </AuthShell>
    );
  }

  const oauthUrl = `${apiBaseUrl}/oauth/login/workos${safeReturnUrl ? `?return_url=${encodeURIComponent(safeReturnUrl)}` : ""}`;

  return effect === "1" && EFFECT_UI_ENABLED ? (
    <EffectAuthRedirectBranch apiBaseUrl={API_BASE_URL} />
  ) : (
    <div className="h-screen">
      <RedirectLoader url={oauthUrl} replace />
    </div>
  );
}
