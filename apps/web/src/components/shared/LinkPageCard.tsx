import type { ReactNode } from "react";

import { LinkPagePanel } from "./LinkPagePanel";

interface LinkPageCardProps {
  children: ReactNode;
}

/** The centred card a page opened from a chat-app link sits in: connect links and secret requests. */
export function LinkPageCard({ children }: LinkPageCardProps) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-black p-4">
      <LinkPagePanel>{children}</LinkPagePanel>
    </div>
  );
}
