import type { ReactNode } from "react";

import { ChatRoute } from "@/features/chat/components/interface/ChatRoute";

export default function ChatLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <ChatRoute />
      {children}
    </>
  );
}
