import { getSetupStatusServer } from "@/features/auth/api/serverSetupStatusApi";
import { AuthShell } from "@/features/auth/components/AuthShell";
import { RegistrationClosedNotice } from "@/features/auth/components/RegistrationClosedNotice";
import { SignInCard } from "@/features/auth/components/SignInCard";
import { SignupForm } from "@/features/auth/components/SignupForm";
import {
  resolveSignupMode,
  type SignupMode,
} from "@/features/auth/utils/signupMode";

const SUBTITLES: Record<SignupMode, string> = {
  first_account: "Set up the administrator account for this GAIA instance.",
  member: "Join this GAIA instance.",
  closed: "This GAIA instance is invite only.",
};

/** Signing up to a self-hosted server: with email and password, or the sign-in card where whoever runs it uses WorkOS. */
export async function SelfhostSignup({
  invite,
}: Readonly<{ invite: string | undefined }>) {
  const status = await getSetupStatusServer();
  if (status.auth_mode !== "local") return <SignInCard hasFailed={false} />;

  const mode = resolveSignupMode(status, invite);
  const isClosed = mode === "closed";
  return (
    <AuthShell
      pose={isClosed ? "door" : "party"}
      title={isClosed ? "Sign-ups are closed" : "Create your account"}
      subtitle={SUBTITLES[mode]}
    >
      {isClosed ? (
        <RegistrationClosedNotice />
      ) : (
        <SignupForm
          invite={invite}
          needsSetupToken={status.setup_token_required}
          redirectTo={mode === "first_account" ? "/setup" : "/redirect"}
        />
      )}
    </AuthShell>
  );
}
