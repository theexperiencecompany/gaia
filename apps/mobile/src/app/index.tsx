import { Redirect } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { ChatScreen } from "@/features/chat/components/ChatScreen";
import { useSessionStore } from "@/lib/session";

export default function Index() {
  const status = useSessionStore((state) => state.status);
  const person = useSessionStore((state) => state.session?.user.id);
  if (status === "loading") return <BootScreen />;
  if (status === "signedOut") return <Redirect href="/login" />;
  // A new screen for each person: one left waiting on the last one's request would wait for good.
  return <ChatScreen key={person} />;
}
