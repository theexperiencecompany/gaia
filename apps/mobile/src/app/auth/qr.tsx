import { useLocalSearchParams } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { QrCode01Icon } from "@/components/icons";
import { completeQrLogin } from "@/features/auth/auth-store";
import { SignInQuestion } from "@/features/auth/components/SignInQuestion";
import { firstParam } from "@/features/auth/link-params";
import { otherServerOf } from "@/features/auth/qr-payload";
import { CLOUD_API_ORIGIN } from "@/lib/constants";
import { useSessionStore } from "@/lib/session";
import { colors } from "@/ui/theme";

const NO_CODE =
  "This sign-in link has no code. On your computer, open Settings, then Link mobile, and scan the new one.";

/** What the person is agreeing to: whose server it is. */
function question(server: string | null) {
  if (server) {
    return {
      title: "Sign in to another server?",
      message: `This code can sign you in to ${server}, which GAIA doesn't run. Whoever does can read everything you send, so only continue if it's yours or you trust them.`,
    };
  }
  return {
    title: "Sign in on this phone?",
    message:
      "Only continue if you just scanned this code from your own computer.",
  };
}

/**
 * Landing route for a sign-in link: `gaiamobile://auth/qr?code=...&api=...`.
 * Any app, page or message can open one, so nothing is claimed until the person agrees.
 */
export default function QrLoginScreen() {
  const params = useLocalSearchParams<{ code?: string; api?: string }>();
  const isRestoring = useSessionStore((state) => state.status === "loading");
  const code = firstParam(params.code) ?? "";
  const apiOrigin = firstParam(params.api) ?? CLOUD_API_ORIGIN;
  // Until the saved session is back, the question can't name the account it replaces.
  if (isRestoring) return <BootScreen />;
  return (
    <SignInQuestion
      key={`${apiOrigin}:${code}`}
      testID="qr-login-screen"
      icon={<QrCode01Icon size={24} color={colors.accent} />}
      {...question(otherServerOf(apiOrigin))}
      workingMessage="Checking your QR code and signing you in…"
      failureTitle="QR sign-in failed"
      refusal={code ? null : NO_CODE}
      signIn={() => completeQrLogin(apiOrigin, code)}
    />
  );
}
