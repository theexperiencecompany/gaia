import { Redirect } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { ChatScreen } from "@/features/chat/components/ChatScreen";
import { useSessionStore } from "@/lib/session";

export default function Index() {
  const status = useSessionStore((state) => state.status);
  if (status === "loading") return <BootScreen />;
  if (status === "signedOut") return <Redirect href="/login" />;
  return <ChatScreen />;
}
