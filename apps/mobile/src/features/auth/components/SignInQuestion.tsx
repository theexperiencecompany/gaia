import { type Href, useRouter } from "expo-router";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { useSessionStore } from "@/lib/session";
import { AuthStatusScreen } from "./AuthStatusScreen";

const HOME: Href = "/";

interface SignInQuestionProps {
  testID: string;
  icon: ReactNode;
  title: string;
  /** What the person is agreeing to; the account it replaces is added. */
  message: string;
  workingMessage: string;
  failureTitle: string;
  /** Why the link cannot be used at all, instead of the question. */
  refusal: string | null;
  signIn: () => Promise<unknown>;
  /** A sign-in this link already belongs to: waited for, and only asked about if it comes to nothing. */
  underWay?: Promise<unknown> | null;
}

/** Asks about one sign-in link, then signs in with it. A newer link gets a question of its own. */
export function SignInQuestion({
  testID,
  icon,
  title,
  message,
  workingMessage,
  failureTitle,
  refusal,
  signIn,
  underWay = null,
}: SignInQuestionProps) {
  const router = useRouter();
  const currentEmail = useSessionStore((state) => state.session?.user.email);
  const [isWorking, setIsWorking] = useState(underWay !== null);
  const [failure, setFailure] = useState<string | null>(null);
  const isShown = useRef(false);
  const error = refusal ?? failure;

  // A slow answer to a link that has since been replaced must not move the newer one's screen.
  const follow = async (attempt: Promise<unknown>) => {
    setIsWorking(true);
    try {
      const session = await attempt;
      if (!isShown.current) return;
      if (session) router.replace(HOME);
      else setIsWorking(false);
    } catch (cause) {
      if (!isShown.current) return;
      setFailure(
        cause instanceof Error
          ? cause.message
          : "Could not sign in. Please try again.",
      );
    }
  };

  useEffect(() => {
    isShown.current = true;
    if (underWay) void follow(underWay);
    return () => {
      isShown.current = false;
    };
  }, []);

  if (error) {
    return (
      <AuthStatusScreen
        testID={testID}
        phase="error"
        title={failureTitle}
        message={error}
        onBack={() => router.replace(HOME)}
      />
    );
  }
  const replaces = currentEmail
    ? ` It replaces ${currentEmail} on this phone.`
    : "";
  return (
    <AuthStatusScreen
      testID={testID}
      phase={isWorking ? "working" : "confirm"}
      icon={icon}
      title={isWorking ? "Signing you in" : title}
      message={isWorking ? workingMessage : `${message}${replaces}`}
      onBack={() => router.replace(HOME)}
      onConfirm={() => void follow(signIn())}
    />
  );
}
