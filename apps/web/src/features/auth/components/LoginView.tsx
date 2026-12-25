import { RedirectLoader } from "@/components/shared/RedirectLoader";
import { resolveInstanceAuthMode } from "@/features/auth/api/serverSetupStatusApi";
import { AuthShell } from "@/features/auth/components/AuthShell";
import { LoginForm } from "@/features/auth/components/LoginForm";
import { SignInCard } from "@/features/auth/components/SignInCard";
import { apiBaseUrl } from "@/lib/api/client";
import { isSelfhostWeb } from "@/lib/selfhost";

interface LoginViewProps {
  /** Where they were going, already checked to be a page of ours. */
  returnUrl?: string;
  /** They are back from a sign-in elsewhere that did not work. */
  hasFailed?: boolean;
}

export async function LoginView({
  returnUrl,
  hasFailed = false,
}: Readonly<LoginViewProps>) {
  // GAIA Cloud has its own card. A self-host instance signs in with email and password, or
  // at the WorkOS page of whoever runs it: they may not have emailed codes switched on.
  const authMode = await resolveInstanceAuthMode();
  if (authMode === "local") {
    return (
      <AuthShell
        title="Welcome back"
        subtitle="Sign in to your self-hosted GAIA instance."
      >
        <LoginForm safeReturnUrl={returnUrl} />
      </AuthShell>
    );
  }

  if (!isSelfhostWeb()) {
    return <SignInCard returnUrl={returnUrl} hasFailed={hasFailed} />;
  }

  const returnQuery = returnUrl
    ? `?return_url=${encodeURIComponent(returnUrl)}`
    : "";
  const oauthUrl = `${apiBaseUrl}/oauth/login/workos${returnQuery}`;

  return (
    <div className="h-screen">
      <RedirectLoader url={oauthUrl} replace />
    </div>
  );
}
