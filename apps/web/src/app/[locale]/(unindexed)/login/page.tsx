import "../../../styles/marketing.css";
import type { Metadata } from "next";

import { RedirectLoader } from "@/components/shared/RedirectLoader";
import { resolveInstanceAuthMode } from "@/features/auth/api/serverSetupStatusApi";
import { AuthShell } from "@/features/auth/components/AuthShell";
import { LoginForm } from "@/features/auth/components/LoginForm";
import { SignInCard } from "@/features/auth/components/SignInCard";
import { apiBaseUrl } from "@/lib/api/client";
import { isSelfhostWeb } from "@/lib/selfhost";
import { generatePageMetadata } from "@/lib/seo";
import { isSafeInternalPath } from "@/lib/url-safety";

export const metadata: Metadata = generatePageMetadata({
  title: "Login",
  description:
    "Sign in to your GAIA account. Access your personal AI assistant to manage tasks, emails, calendar, goals, and boost your productivity.",
  path: "/login",
  keywords: ["GAIA Login", "Sign In", "Account Access", "User Login"],
  noIndex: true,
});

export default async function LoginPage({
  searchParams,
}: Readonly<{
  searchParams: Promise<{
    return_url?: string;
    error?: string;
  }>;
}>) {
  const { return_url: returnUrl, error } = await searchParams;
  // URL-parser validation rejects `//evil.com`, `/\evil.com`, and
  // whitespace/control-character smuggling (`/\t/evil.com`).
  const safeReturnUrl =
    returnUrl && isSafeInternalPath(returnUrl) ? returnUrl : undefined;
  // GAIA Cloud has its own card. A self-host instance signs in with email and password, or
  // at the WorkOS page of whoever runs it: they may not have emailed codes switched on.
  const authMode = await resolveInstanceAuthMode();
  if (authMode === "local") {
    return (
      <AuthShell
        pose="wink"
        title="Welcome back"
        subtitle="Sign in to your self-hosted GAIA instance."
      >
        <LoginForm safeReturnUrl={safeReturnUrl} />
      </AuthShell>
    );
  }

  if (!isSelfhostWeb()) {
    return (
      <SignInCard returnUrl={safeReturnUrl} hasFailed={error !== undefined} />
    );
  }

  const returnQuery = safeReturnUrl
    ? `?return_url=${encodeURIComponent(safeReturnUrl)}`
    : "";
  const oauthUrl = `${apiBaseUrl}/oauth/login/workos${returnQuery}`;

  return (
    <div className="h-screen">
      <RedirectLoader url={oauthUrl} replace />
    </div>
  );
}
