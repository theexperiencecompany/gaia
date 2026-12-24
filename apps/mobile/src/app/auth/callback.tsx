import { useLocalSearchParams } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { UserCircleIcon } from "@/components/icons";
import {
  providerSignInUnderWay,
  signInWithToken,
} from "@/features/auth/auth-store";
import { SignInQuestion } from "@/features/auth/components/SignInQuestion";
import { firstParam } from "@/features/auth/link-params";
import { useSessionStore } from "@/lib/session";
import { colors } from "@/ui/theme";

const NO_SESSION = "This sign-in link has no session. Please try again.";

/**
 * Where Apple and Google sign-in comes back to: `gaiamobile://auth/callback?token=...` or `?error=...`.
 * Android opens it beside the login screen that is waiting for it. Any app, page or message can
 * open one too, so a link nobody here is waiting for signs in only once the person agrees.
 */
export default function AuthCallbackScreen() {
  const params = useLocalSearchParams<{ token?: string; error?: string }>();
  const isRestoring = useSessionStore((state) => state.status === "loading");
  const token = firstParam(params.token) ?? "";
  const error = firstParam(params.error);
  const refusal = error ? `Sign-in was not completed: ${error}` : NO_SESSION;
  if (isRestoring) return <BootScreen />;
  return (
    <SignInQuestion
      key={error ?? token}
      testID="auth-callback-screen"
      icon={<UserCircleIcon size={24} color={colors.accent} />}
      title="Finish signing in?"
      message="Only continue if you just signed in with Apple or Google yourself."
      workingMessage="Finishing sign-in…"
      failureTitle="Sign-in failed"
      refusal={token && !error ? null : refusal}
      signIn={() => signInWithToken(token)}
      underWay={providerSignInUnderWay()}
    />
  );
}
