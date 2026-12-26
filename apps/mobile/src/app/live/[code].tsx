import { useLocalSearchParams } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { LinkSignIn, LivePageRedirect } from "@/features/browser/LinkSignIn";
import { useSessionStore } from "@/lib/session";
import { canSignInToSites } from "../../../modules/site-sign-in";

/** Landing route for a link GAIA texts: `heygaia.io/live/<code>`. */
export default function LiveLinkScreen() {
  const { code, chat } = useLocalSearchParams<{
    code: string;
    chat?: string;
  }>();
  const status = useSessionStore((state) => state.status);
  if (status === "loading") return <BootScreen />;
  // Signed out, the app cannot tell whose link it is; the web page works by its code alone.
  if (status === "signedOut" || !canSignInToSites)
    return <LivePageRedirect code={code} />;
  return <LinkSignIn key={code} code={code} chat={chat} />;
}
