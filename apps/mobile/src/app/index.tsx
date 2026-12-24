import { Redirect } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { ChatScreen } from "@/features/chat/components/ChatScreen";
import { useSignedInHome } from "@/features/onboarding/hooks/useSignedInHome";
import { useSessionStore } from "@/lib/session";

function SignedInHome() {
  const home = useSignedInHome();
  if (home === "asking") return <BootScreen />;
  if (home === "onboarding") return <Redirect href="/onboarding" />;
  return <ChatScreen />;
}

export default function Index() {
  const status = useSessionStore((state) => state.status);
  const person = useSessionStore((state) => state.session?.user.id);
  if (status === "loading") return <BootScreen />;
  if (status === "signedOut") return <Redirect href="/login" />;
  // A new screen for each person: one left waiting on the last one's request would wait for good.
  return <SignedInHome key={person} />;
}
