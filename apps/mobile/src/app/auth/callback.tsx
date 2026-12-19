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
  const [state, setState] = useState<{
    phase: "working" | "error";
    message: string;
  }>({ phase: "working", message: "Finishing Google sign-in…" });

  useEffect(() => {
    if (error) {
      setState({
        phase: "error",
        message: `Sign-in was not completed: ${error}`,
      });
      return;
    }
    if (!token) {
      setState({
        phase: "error",
        message: "This sign-in link has no session. Please try again.",
      });
      return;
    }
    let cancelled = false;
    signInWithToken(token, apiOrigin)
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
              : "Could not complete sign-in. Please try again.",
        });
      });
    return () => {
      cancelled = true;
    };
  }, [apiOrigin, error, router, token]);

  return (
    <AuthStatusScreen
      testID="auth-callback-screen"
      phase={state.phase}
      title={state.phase === "working" ? "Signing you in" : "Sign-in failed"}
      message={state.message}
      onBack={() => router.replace("/login")}
    />
  );
}
