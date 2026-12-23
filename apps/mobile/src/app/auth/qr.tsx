import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { completeQrLogin } from "@/features/auth/auth-store";
import { AuthStatusScreen } from "@/features/auth/components/AuthStatusScreen";
import { CLOUD_API_ORIGIN } from "@/lib/constants";

const NO_CODE =
  "This sign-in link has no code. On your computer, open Settings, then Link mobile, and scan the new one.";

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
  const [failure, setFailure] = useState<string | null>(null);
  const error = code ? failure : NO_CODE;

  useEffect(() => {
    if (!code) return;
    let cancelled = false;
    completeQrLogin(apiOrigin, code)
      .then(() => {
        if (!cancelled) router.replace("/");
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setFailure(
          cause instanceof Error
            ? cause.message
            : "This QR code could not be used. It may have expired.",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [apiOrigin, code, router]);

  return (
    <AuthStatusScreen
      testID="qr-login-screen"
      phase={error ? "error" : "working"}
      title={error ? "QR sign-in failed" : "Signing you in"}
      message={error ?? "Checking your QR code and signing you in…"}
      onBack={() => router.replace("/login")}
    />
  );
}
