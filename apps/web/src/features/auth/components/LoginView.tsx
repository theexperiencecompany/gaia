import { SignInCard } from "@/features/auth/components/SignInCard";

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
  // Written out, not isSelfhostWeb(): the build then drops the branch, and its code, from GAIA Cloud.
  if (process.env.NEXT_PUBLIC_GAIA_SELFHOST === "true") {
    const { SelfhostLogin } = await import("./SelfhostLogin");
    return <SelfhostLogin returnUrl={returnUrl} />;
  }
  return <SignInCard returnUrl={returnUrl} hasFailed={hasFailed} />;
}
