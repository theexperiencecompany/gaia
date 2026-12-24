import { useRouter } from "expo-router";
import { useEffect } from "react";

/**
 * Android opens the end of an app's sign-in as a link. The screen that started it
 * reads the outcome, so this one only steps aside; a cold start has none and gets the chat.
 */
export default function ConnectedRoute() {
  const router = useRouter();
  useEffect(() => {
    if (router.canGoBack()) router.back();
    else router.replace("/");
  }, [router]);
  return null;
}
