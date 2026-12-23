import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { signInWithToken } from "@/features/auth/auth-store";
import { AuthStatusScreen } from "@/features/auth/components/AuthStatusScreen";
import { CLOUD_API_ORIGIN } from "@/lib/constants";

function firstParam(value: string | string[] | undefined): string | undefined {
  if (Array.isArray(value)) return value[0];
  return value;
}

/** OAuth deep-link callback: `gaiamobile://auth/callback?token=...` or `?error=...`. */
export default function AuthCallbackScreen() {
  const router = useRouter();
  const params = useLocalSearchParams<{
    token?: string;
    error?: string;
    api?: string;
  }>();
  const token = firstParam(params.token);
  const error = firstParam(params.error);
  const apiOrigin = firstParam(params.api)?.trim() || CLOUD_API_ORIGIN;
  const [failure, setFailure] = useState<string | null>(null);
  const refusal = error
    ? `Sign-in was not completed: ${error}`
    : token
      ? null
      : "This sign-in link has no session. Please try again.";
  const shown = refusal ?? failure;

  useEffect(() => {
    if (error || !token) return;
    let cancelled = false;
    signInWithToken(token, apiOrigin)
      .then(() => {
        if (!cancelled) router.replace("/");
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setFailure(
          cause instanceof Error
            ? cause.message
            : "Could not complete sign-in. Please try again.",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [apiOrigin, error, router, token]);

  return (
    <AuthStatusScreen
      testID="auth-callback-screen"
      phase={shown ? "error" : "working"}
      title={!shown ? "Signing you in" : "Sign-in failed"}
      message={shown ?? "Finishing sign-in…"}
      onBack={() => router.replace("/login")}
    />
  );
}
