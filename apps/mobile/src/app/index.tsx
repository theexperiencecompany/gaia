import { Redirect } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { AccountLockedScreen } from "@/features/auth/components/AccountLockedScreen";
import { ChatScreen } from "@/features/chat/components/ChatScreen";
import { useSessionStore } from "@/lib/session";

export default function Index() {
  const status = useSessionStore((state) => state.status);
  const person = useSessionStore((state) => state.session?.user.id);
  const eraseAfter = useSessionStore((state) => state.session?.user.eraseAfter);
  if (status === "loading") return <BootScreen />;
  if (status === "signedOut") return <Redirect href="/login" />;
  if (eraseAfter) return <AccountLockedScreen eraseAfter={eraseAfter} />;
  // A new screen for each person: one left waiting on the last one's request would wait for good.
  return <ChatScreen key={person} />;
}
