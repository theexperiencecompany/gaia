import { RedirectLoader } from "@/components/shared/RedirectLoader";
import { resolveInstanceAuthMode } from "@/features/auth/api/serverSetupStatusApi";
import { AuthShell } from "@/features/auth/components/AuthShell";
import { LoginForm } from "@/features/auth/components/LoginForm";
import { apiBaseUrl } from "@/lib/api/client";

/**
 * Signing in to a self-hosted server: with email and password, or at the WorkOS page of whoever
 * runs it, who may not have emailed codes switched on.
 */
export async function SelfhostLogin({
  returnUrl,
}: Readonly<{ returnUrl: string | undefined }>) {
  if ((await resolveInstanceAuthMode()) === "local") {
    return (
      <AuthShell
        pose="wink"
        title="Welcome back"
        subtitle="Sign in to your self-hosted GAIA instance."
      >
        <LoginForm safeReturnUrl={returnUrl} />
      </AuthShell>
    );
  }

  const returnQuery = returnUrl
    ? `?return_url=${encodeURIComponent(returnUrl)}`
    : "";
  return (
    <div className="h-screen">
      <RedirectLoader
        url={`${apiBaseUrl}/oauth/login/workos${returnQuery}`}
        replace
      />
    </div>
  );
}
