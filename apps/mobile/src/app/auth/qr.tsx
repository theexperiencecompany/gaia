import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useRef, useState } from "react";
import { BootScreen } from "@/components/BootScreen";
import { completeQrLogin } from "@/features/auth/auth-store";
import { AuthStatusScreen } from "@/features/auth/components/AuthStatusScreen";
import { otherServerOf } from "@/features/auth/qr-payload";
import { CLOUD_API_ORIGIN } from "@/lib/constants";
import { useSessionStore } from "@/lib/session";

const NO_CODE =
  "This sign-in link has no code. On your computer, open Settings, then Link mobile, and scan the new one.";

function firstParam(value: string | string[] | undefined): string | undefined {
  if (Array.isArray(value)) return value[0];
  return value;
}

/** What the person is agreeing to: whose server it is, and which account it replaces. */
function question(server: string | null, currentEmail: string | undefined) {
  const replaces = currentEmail
    ? ` It replaces ${currentEmail} on this phone.`
    : "";
  if (server) {
    return {
      title: "Sign in to another server?",
      message: `This code can sign you in to ${server}, which GAIA doesn't run. Whoever does can read everything you send, so only continue if it's yours or you trust them.${replaces}`,
    };
  }
  return {
    title: "Sign in on this phone?",
    message: `Only continue if you just scanned this code from your own computer.${replaces}`,
  };
}

interface SignInQuestionProps {
  code: string | undefined;
  apiOrigin: string;
}

/** Asks about one link, then signs in with it. A newer link gets a question of its own. */
function SignInQuestion({ code, apiOrigin }: SignInQuestionProps) {
  const router = useRouter();
  const currentEmail = useSessionStore((state) => state.session?.user.email);
  const [isWorking, setIsWorking] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const isShown = useRef(false);
  const error = code ? failure : NO_CODE;
  const ask = question(otherServerOf(apiOrigin), currentEmail);

  useEffect(() => {
    isShown.current = true;
    return () => {
      isShown.current = false;
    };
  }, []);

  // A slow answer to a link that has since been replaced must not move the newer one's screen.
  const signIn = async (oneTimeCode: string) => {
    setIsWorking(true);
    try {
      await completeQrLogin(apiOrigin, oneTimeCode);
      if (isShown.current) router.replace("/");
    } catch (cause) {
      if (!isShown.current) return;
      setFailure(
        cause instanceof Error
          ? cause.message
          : "This QR code could not be used. It may have expired.",
      );
    }
  };

  if (error) {
    return (
      <AuthStatusScreen
        testID="qr-login-screen"
        phase="error"
        title="QR sign-in failed"
        message={error}
        onBack={() => router.replace("/")}
      />
    );
  }
  return (
    <AuthStatusScreen
      testID="qr-login-screen"
      phase={isWorking ? "working" : "confirm"}
      title={isWorking ? "Signing you in" : ask.title}
      message={
        isWorking ? "Checking your QR code and signing you in…" : ask.message
      }
      onBack={() => router.replace("/")}
      onConfirm={() => code && void signIn(code)}
    />
  );
}

/**
 * Landing route for a sign-in link: `gaiamobile://auth/qr?code=...&api=...`.
 * Any app, page or message can open one, so nothing is claimed until the person agrees.
 */
export default function QrLoginScreen() {
  const params = useLocalSearchParams<{ code?: string; api?: string }>();
  const isRestoring = useSessionStore((state) => state.status === "loading");
  const code = firstParam(params.code)?.trim();
  const apiOrigin = firstParam(params.api)?.trim() || CLOUD_API_ORIGIN;
  // Until the saved session is back, the question can't name the account it replaces.
  if (isRestoring) return <BootScreen />;
  return (
    <SignInQuestion
      key={`${apiOrigin}:${code}`}
      code={code}
      apiOrigin={apiOrigin}
    />
  );
}
