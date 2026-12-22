import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { completeQrLogin } from "@/features/auth/auth-store";
import { AuthStatusScreen } from "@/features/auth/components/AuthStatusScreen";
import { CLOUD_API_ORIGIN } from "@/lib/constants";

function firstParam(value: string | string[] | undefined): string | undefined {
  if (Array.isArray(value)) return value[0];
  return value;
}

/**
 * Landing route for a scanned QR code: `gaiamobile://auth/qr?code=...&api=...`.
 * Claims the one-time code against the origin the QR named, then lands in chat.
 */
export default function QrLoginScreen() {
  const router = useRouter();
  const params = useLocalSearchParams<{ code?: string; api?: string }>();
  const code = firstParam(params.code)?.trim();
  const apiOrigin = firstParam(params.api)?.trim() || CLOUD_API_ORIGIN;
  const [state, setState] = useState<{
    phase: "working" | "error";
    message: string;
  }>({
    phase: "working",
    message: "Checking your QR code and signing you in…",
  });

  useEffect(() => {
    if (!code) {
      setState({
        phase: "error",
        message:
          "This sign-in link has no code. On your computer, open Settings, then Link mobile, and scan the new one.",
      });
      return;
    }
    let cancelled = false;
    completeQrLogin(apiOrigin, code)
      .then(() => {
        if (!cancelled) router.replace("/");
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setState({
          phase: "error",
          message:
            cause instanceof Error
              ? cause.message
              : "This QR code could not be used. It may have expired.",
        });
      });
    return () => {
      cancelled = true;
    };
  }, [apiOrigin, code, router]);

  return (
    <AuthStatusScreen
      testID="qr-login-screen"
      phase={state.phase}
      title={state.phase === "working" ? "Signing you in" : "QR sign-in failed"}
      message={state.message}
      onBack={() => router.replace("/login")}
    />
  );
}
